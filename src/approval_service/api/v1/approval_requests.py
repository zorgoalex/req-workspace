from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from approval_service.auth import (
    AuthContext,
    ensure_workspace_access,
    require_action,
)
from approval_service.database import get_session
from approval_service.domain import Action, ApprovalStatus, SourceType
from approval_service.idempotency import (
    claim_idempotency,
    complete_idempotency,
    replay_response,
    validate_idempotency_key,
)
from approval_service.schemas import (
    ApprovalRequestListResponse,
    ApprovalRequestResponse,
    ApproveRequest,
    CancelRequest,
    CreateApprovalRequest,
    RejectRequest,
    approval_to_response,
    response_json,
)
from approval_service.services import (
    cancel_approval_request,
    create_approval_request,
    decide_approval_request,
    get_approval_request,
    list_approval_requests,
)

router = APIRouter(prefix="/workspaces/{workspace_id}/approval-requests", tags=["approvals"])
type Session = Annotated[AsyncSession, Depends(get_session)]
type IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key")]
type CreateActor = Annotated[AuthContext, Depends(require_action(Action.CREATE))]
type ReadActor = Annotated[AuthContext, Depends(require_action(Action.READ))]
type DecideActor = Annotated[AuthContext, Depends(require_action(Action.DECIDE))]
type CancelActor = Annotated[AuthContext, Depends(require_action(Action.CANCEL))]


@router.post("", response_model=ApprovalRequestResponse, status_code=status.HTTP_201_CREATED)
async def create_request(
    workspace_id: str,
    payload: CreateApprovalRequest,
    request: Request,
    session: Session,
    actor: CreateActor,
    idempotency_key: IdempotencyKey = None,
) -> JSONResponse:
    ensure_workspace_access(actor, workspace_id)
    key = validate_idempotency_key(idempotency_key)
    request_payload = payload.model_dump(mode="json", by_alias=True)

    async with session.begin():
        claim = await claim_idempotency(
            session,
            workspace_id=workspace_id,
            user_id=actor.user_id,
            method=request.method,
            path=request.url.path,
            key=key,
            payload=request_payload,
        )
        if claim.replay:
            return replay_response(claim)
        approval = await create_approval_request(
            session,
            workspace_id=workspace_id,
            actor=actor,
            payload=payload,
        )
        body = response_json(approval_to_response(approval))
        complete_idempotency(claim, status_code=status.HTTP_201_CREATED, response_body=body)

    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=body,
        headers={"Location": f"{request.url.path}/{approval.id}"},
    )


@router.get("", response_model=ApprovalRequestListResponse)
async def list_requests(
    workspace_id: str,
    session: Session,
    actor: ReadActor,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: str | None = None,
    request_status: Annotated[ApprovalStatus | None, Query(alias="status")] = None,
    source_type: Annotated[SourceType | None, Query(alias="sourceType")] = None,
) -> ApprovalRequestListResponse:
    ensure_workspace_access(actor, workspace_id)
    items, next_cursor = await list_approval_requests(
        session,
        workspace_id=workspace_id,
        limit=limit,
        cursor=cursor,
        status=request_status,
        source_type=source_type,
    )
    return ApprovalRequestListResponse(
        items=[approval_to_response(item) for item in items],
        next_cursor=next_cursor,
    )


@router.get("/{request_id}", response_model=ApprovalRequestResponse)
async def get_request(
    workspace_id: str,
    request_id: UUID,
    session: Session,
    actor: ReadActor,
) -> ApprovalRequestResponse:
    ensure_workspace_access(actor, workspace_id)
    approval = await get_approval_request(
        session,
        workspace_id=workspace_id,
        request_id=request_id,
    )
    return approval_to_response(approval)


@router.post("/{request_id}/approve", response_model=ApprovalRequestResponse)
async def approve_request(
    workspace_id: str,
    request_id: UUID,
    payload: ApproveRequest,
    request: Request,
    session: Session,
    actor: DecideActor,
    idempotency_key: IdempotencyKey = None,
) -> JSONResponse:
    ensure_workspace_access(actor, workspace_id)
    key = validate_idempotency_key(idempotency_key)
    request_payload = payload.model_dump(mode="json", by_alias=True)
    async with session.begin():
        claim = await claim_idempotency(
            session,
            workspace_id=workspace_id,
            user_id=actor.user_id,
            method=request.method,
            path=request.url.path,
            key=key,
            payload=request_payload,
        )
        if claim.replay:
            return replay_response(claim)
        approval = await decide_approval_request(
            session,
            workspace_id=workspace_id,
            request_id=request_id,
            actor=actor,
            target_status=ApprovalStatus.APPROVED,
            comment=payload.comment,
        )
        body = response_json(approval_to_response(approval))
        complete_idempotency(claim, status_code=200, response_body=body)
    return JSONResponse(status_code=200, content=body)


@router.post("/{request_id}/reject", response_model=ApprovalRequestResponse)
async def reject_request(
    workspace_id: str,
    request_id: UUID,
    payload: RejectRequest,
    request: Request,
    session: Session,
    actor: DecideActor,
    idempotency_key: IdempotencyKey = None,
) -> JSONResponse:
    ensure_workspace_access(actor, workspace_id)
    key = validate_idempotency_key(idempotency_key)
    request_payload = payload.model_dump(mode="json", by_alias=True)
    async with session.begin():
        claim = await claim_idempotency(
            session,
            workspace_id=workspace_id,
            user_id=actor.user_id,
            method=request.method,
            path=request.url.path,
            key=key,
            payload=request_payload,
        )
        if claim.replay:
            return replay_response(claim)
        approval = await decide_approval_request(
            session,
            workspace_id=workspace_id,
            request_id=request_id,
            actor=actor,
            target_status=ApprovalStatus.REJECTED,
            reason=payload.reason,
        )
        body = response_json(approval_to_response(approval))
        complete_idempotency(claim, status_code=200, response_body=body)
    return JSONResponse(status_code=200, content=body)


@router.post("/{request_id}/cancel", response_model=ApprovalRequestResponse)
async def cancel_request(
    workspace_id: str,
    request_id: UUID,
    payload: CancelRequest,
    request: Request,
    session: Session,
    actor: CancelActor,
    idempotency_key: IdempotencyKey = None,
) -> JSONResponse:
    ensure_workspace_access(actor, workspace_id)
    key = validate_idempotency_key(idempotency_key)
    request_payload = payload.model_dump(mode="json", by_alias=True)
    async with session.begin():
        claim = await claim_idempotency(
            session,
            workspace_id=workspace_id,
            user_id=actor.user_id,
            method=request.method,
            path=request.url.path,
            key=key,
            payload=request_payload,
        )
        if claim.replay:
            return replay_response(claim)
        approval = await cancel_approval_request(
            session,
            workspace_id=workspace_id,
            request_id=request_id,
            actor=actor,
            reason=payload.reason,
        )
        body = response_json(approval_to_response(approval))
        complete_idempotency(claim, status_code=200, response_body=body)
    return JSONResponse(status_code=200, content=body)
