import base64
import json
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from approval_service.auth import AuthContext
from approval_service.domain import ApprovalStatus, SourceType
from approval_service.errors import APIError
from approval_service.models import (
    ApprovalRequest,
    ApprovalRequestReviewer,
    AuditLog,
    OutboxEvent,
)
from approval_service.schemas import CreateApprovalRequest


def _encode_cursor(request: ApprovalRequest) -> str:
    raw = json.dumps([request.created_at.isoformat(), str(request.id)], separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        padding = "=" * (-len(cursor) % 4)
        timestamp, request_id = json.loads(
            base64.urlsafe_b64decode(cursor + padding).decode("utf-8")
        )
        created_at = datetime.fromisoformat(timestamp)
        if created_at.tzinfo is None:
            raise ValueError("Cursor timestamp must include a timezone")
        return created_at, UUID(request_id)
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise APIError(422, "invalid_cursor", "The pagination cursor is invalid") from exc


def _reviewer_ids(request: ApprovalRequest) -> set[str]:
    return {reviewer.reviewer_user_id for reviewer in request.reviewers}


def _add_change_records(
    session: AsyncSession,
    *,
    request: ApprovalRequest,
    actor_user_id: str,
    action: str,
    previous_status: str | None,
) -> None:
    session.add(
        AuditLog(
            workspace_id=request.workspace_id,
            request_id=request.id,
            actor_user_id=actor_user_id,
            action=action,
            previous_status=previous_status,
            new_status=request.status,
            details={"sourceType": request.source_type},
        )
    )
    session.add(
        OutboxEvent(
            workspace_id=request.workspace_id,
            aggregate_type="approval_request",
            aggregate_id=request.id,
            event_type=f"approval_request.{action}",
            schema_version=1,
            payload={
                "requestId": str(request.id),
                "workspaceId": request.workspace_id,
                "sourceType": request.source_type,
                "status": request.status,
                "actorUserId": actor_user_id,
            },
        )
    )


async def create_approval_request(
    session: AsyncSession,
    *,
    workspace_id: str,
    actor: AuthContext,
    payload: CreateApprovalRequest,
) -> ApprovalRequest:
    now = datetime.now(UTC)
    request = ApprovalRequest(
        workspace_id=workspace_id,
        source_type=payload.source_type.value,
        source_id=payload.source_id,
        title=payload.title,
        description=payload.description,
        status=ApprovalStatus.PENDING.value,
        created_by_user_id=actor.user_id,
        created_at=now,
        updated_at=now,
        reviewers=[
            ApprovalRequestReviewer(reviewer_user_id=reviewer_id)
            for reviewer_id in payload.reviewer_user_ids
        ],
    )
    session.add(request)
    await session.flush()
    _add_change_records(
        session,
        request=request,
        actor_user_id=actor.user_id,
        action="created",
        previous_status=None,
    )
    await session.flush()
    return request


async def get_approval_request(
    session: AsyncSession,
    *,
    workspace_id: str,
    request_id: UUID,
    for_update: bool = False,
) -> ApprovalRequest:
    query = (
        select(ApprovalRequest)
        .where(
            ApprovalRequest.id == request_id,
            ApprovalRequest.workspace_id == workspace_id,
        )
        .options(selectinload(ApprovalRequest.reviewers))
    )
    if for_update:
        query = query.with_for_update()
    request = await session.scalar(query)
    if request is None:
        raise APIError(404, "approval_request_not_found", "Approval request was not found")
    return request


async def list_approval_requests(
    session: AsyncSession,
    *,
    workspace_id: str,
    limit: int,
    cursor: str | None,
    status: ApprovalStatus | None,
    source_type: SourceType | None,
) -> tuple[list[ApprovalRequest], str | None]:
    conditions = [ApprovalRequest.workspace_id == workspace_id]
    if status is not None:
        conditions.append(ApprovalRequest.status == status.value)
    if source_type is not None:
        conditions.append(ApprovalRequest.source_type == source_type.value)
    if cursor is not None:
        created_at, request_id = _decode_cursor(cursor)
        conditions.append(
            or_(
                ApprovalRequest.created_at < created_at,
                and_(
                    ApprovalRequest.created_at == created_at,
                    ApprovalRequest.id < request_id,
                ),
            )
        )

    result = list(
        (
            await session.scalars(
                select(ApprovalRequest)
                .where(*conditions)
                .options(selectinload(ApprovalRequest.reviewers))
                .order_by(ApprovalRequest.created_at.desc(), ApprovalRequest.id.desc())
                .limit(limit + 1)
            )
        ).all()
    )
    has_more = len(result) > limit
    items = result[:limit]
    next_cursor = _encode_cursor(items[-1]) if has_more and items else None
    return items, next_cursor


async def decide_approval_request(
    session: AsyncSession,
    *,
    workspace_id: str,
    request_id: UUID,
    actor: AuthContext,
    target_status: ApprovalStatus,
    comment: str | None = None,
    reason: str | None = None,
) -> ApprovalRequest:
    request = await get_approval_request(
        session,
        workspace_id=workspace_id,
        request_id=request_id,
        for_update=True,
    )
    if actor.user_id not in _reviewer_ids(request):
        raise APIError(403, "reviewer_required", "Only an assigned reviewer may decide")
    if request.status != ApprovalStatus.PENDING.value:
        raise APIError(409, "request_already_final", "Approval request is already final")

    previous_status = request.status
    now = datetime.now(UTC)
    request.status = target_status.value
    request.decision_comment = comment if target_status is ApprovalStatus.APPROVED else None
    request.decision_reason = reason if target_status is ApprovalStatus.REJECTED else None
    request.decided_by_user_id = actor.user_id
    request.decided_at = now
    request.updated_at = now
    _add_change_records(
        session,
        request=request,
        actor_user_id=actor.user_id,
        action=target_status.value,
        previous_status=previous_status,
    )
    await session.flush()
    return request


async def cancel_approval_request(
    session: AsyncSession,
    *,
    workspace_id: str,
    request_id: UUID,
    actor: AuthContext,
    reason: str,
) -> ApprovalRequest:
    request = await get_approval_request(
        session,
        workspace_id=workspace_id,
        request_id=request_id,
        for_update=True,
    )
    if actor.user_id != request.created_by_user_id and actor.user_id not in _reviewer_ids(request):
        raise APIError(
            403,
            "cancel_actor_required",
            "Only the author or an assigned reviewer may cancel",
        )
    if request.status != ApprovalStatus.PENDING.value:
        raise APIError(409, "request_already_final", "Approval request is already final")

    previous_status = request.status
    now = datetime.now(UTC)
    request.status = ApprovalStatus.CANCELLED.value
    request.decision_comment = None
    request.decision_reason = reason
    request.decided_by_user_id = actor.user_id
    request.decided_at = now
    request.updated_at = now
    _add_change_records(
        session,
        request=request,
        actor_user_id=actor.user_id,
        action="cancelled",
        previous_status=previous_status,
    )
    await session.flush()
    return request
