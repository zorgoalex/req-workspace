from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from pydantic.alias_generators import to_camel

from approval_service.domain import ApprovalStatus, SourceType
from approval_service.models import ApprovalRequest

ExternalId = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$",
    ),
]
SourceId = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=256,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,255}$",
    ),
]
ShortText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=300),
]
LongText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=4000),
]


class APIModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="forbid",
    )


class CreateApprovalRequest(APIModel):
    source_type: SourceType
    source_id: SourceId
    title: ShortText
    description: LongText | None = None
    reviewer_user_ids: list[ExternalId] = Field(min_length=1, max_length=100)

    @field_validator("reviewer_user_ids")
    @classmethod
    def reviewers_must_be_unique(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("reviewerUserIds must contain unique identifiers")
        return value


class ApproveRequest(APIModel):
    comment: LongText | None = None


class RejectRequest(APIModel):
    reason: LongText


class CancelRequest(APIModel):
    reason: LongText


class ApprovalRequestResponse(APIModel):
    id: UUID
    workspace_id: str
    source_type: SourceType
    source_id: str
    title: str
    description: str | None
    reviewer_user_ids: list[str]
    status: ApprovalStatus
    created_by_user_id: str
    decision_comment: str | None
    decision_reason: str | None
    decided_by_user_id: str | None
    decided_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ApprovalRequestListResponse(APIModel):
    items: list[ApprovalRequestResponse]
    next_cursor: str | None = None


def approval_to_response(request: ApprovalRequest) -> ApprovalRequestResponse:
    return ApprovalRequestResponse(
        id=request.id,
        workspace_id=request.workspace_id,
        source_type=SourceType(request.source_type),
        source_id=request.source_id,
        title=request.title,
        description=request.description,
        reviewer_user_ids=sorted(item.reviewer_user_id for item in request.reviewers),
        status=ApprovalStatus(request.status),
        created_by_user_id=request.created_by_user_id,
        decision_comment=request.decision_comment,
        decision_reason=request.decision_reason,
        decided_by_user_id=request.decided_by_user_id,
        decided_at=request.decided_at,
        created_at=request.created_at,
        updated_at=request.updated_at,
    )


def response_json(response: BaseModel) -> dict[str, Any]:
    return response.model_dump(mode="json", by_alias=True)
