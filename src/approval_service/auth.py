import re
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header

from approval_service.domain import Action
from approval_service.errors import APIError

IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")


@dataclass(frozen=True, slots=True)
class AuthContext:
    workspace_id: str
    user_id: str
    actions: frozenset[str]


def _valid_identifier(value: str | None) -> bool:
    return value is not None and IDENTIFIER_PATTERN.fullmatch(value) is not None


async def get_auth_context(
    auth_workspace_id: Annotated[str | None, Header(alias="X-Workspace-Id")] = None,
    auth_user_id: Annotated[str | None, Header(alias="X-User-Id")] = None,
    actions_header: Annotated[str | None, Header(alias="X-Actions")] = None,
) -> AuthContext:
    if not _valid_identifier(auth_workspace_id) or not _valid_identifier(auth_user_id):
        raise APIError(401, "invalid_auth_context", "Valid auth headers are required")
    if actions_header is None:
        raise APIError(401, "invalid_auth_context", "Valid auth headers are required")

    assert auth_workspace_id is not None
    assert auth_user_id is not None
    actions = frozenset(item.strip() for item in actions_header.split(",") if item.strip())
    return AuthContext(
        workspace_id=auth_workspace_id,
        user_id=auth_user_id,
        actions=actions,
    )


def require_action(action: Action):  # type: ignore[no-untyped-def]
    async def dependency(
        context: Annotated[AuthContext, Depends(get_auth_context)],
    ) -> AuthContext:
        if action.value not in context.actions:
            raise APIError(403, "forbidden", "The requested action is not allowed")
        return context

    return dependency


def ensure_workspace_access(context: AuthContext, workspace_id: str) -> None:
    if context.workspace_id != workspace_id:
        raise APIError(403, "workspace_mismatch", "Workspace access is not allowed")
