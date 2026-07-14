import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from approval_service.errors import APIError
from approval_service.models import IdempotencyRecord

IDEMPOTENCY_KEY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")


@dataclass(slots=True)
class IdempotencyClaim:
    record: IdempotencyRecord
    replay: bool


def validate_idempotency_key(value: str | None) -> str:
    if value is None:
        raise APIError(400, "idempotency_key_required", "Idempotency-Key is required")
    if IDEMPOTENCY_KEY_PATTERN.fullmatch(value) is None:
        raise APIError(400, "invalid_idempotency_key", "Idempotency-Key has an invalid format")
    return value


def request_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def claim_idempotency(
    session: AsyncSession,
    *,
    workspace_id: str,
    user_id: str,
    method: str,
    path: str,
    key: str,
    payload: dict[str, Any],
) -> IdempotencyClaim:
    digest = request_hash(payload)
    record = IdempotencyRecord(
        workspace_id=workspace_id,
        user_id=user_id,
        http_method=method,
        request_path=path,
        idempotency_key=key,
        request_hash=digest,
    )

    try:
        async with session.begin_nested():
            session.add(record)
            await session.flush()
        return IdempotencyClaim(record=record, replay=False)
    except IntegrityError:
        existing = await session.scalar(
            select(IdempotencyRecord).where(
                IdempotencyRecord.workspace_id == workspace_id,
                IdempotencyRecord.user_id == user_id,
                IdempotencyRecord.http_method == method,
                IdempotencyRecord.request_path == path,
                IdempotencyRecord.idempotency_key == key,
            )
        )
        if existing is None:
            raise APIError(
                409, "idempotency_conflict", "The request could not be replayed"
            ) from None
        if existing.request_hash != digest:
            raise APIError(
                409,
                "idempotency_key_reused",
                "Idempotency-Key was already used with a different request",
            ) from None
        if existing.response_status is None or existing.response_body is None:
            raise APIError(
                409, "request_in_progress", "A request with this key is in progress"
            ) from None
        return IdempotencyClaim(record=existing, replay=True)


def complete_idempotency(
    claim: IdempotencyClaim,
    *,
    status_code: int,
    response_body: dict[str, Any],
) -> None:
    claim.record.response_status = status_code
    claim.record.response_body = response_body


def replay_response(claim: IdempotencyClaim) -> JSONResponse:
    if claim.record.response_status is None or claim.record.response_body is None:
        raise APIError(409, "request_in_progress", "A request with this key is in progress")
    return JSONResponse(
        status_code=claim.record.response_status,
        content=claim.record.response_body,
        headers={"Idempotent-Replayed": "true"},
    )
