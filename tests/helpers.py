from collections.abc import Iterable
from typing import Any

from httpx import AsyncClient, Response


def auth_headers(
    user_id: str,
    actions: Iterable[str],
    *,
    workspace_id: str = "ws_1",
    idempotency_key: str | None = None,
) -> dict[str, str]:
    headers = {
        "X-Workspace-Id": workspace_id,
        "X-User-Id": user_id,
        "X-Actions": ",".join(actions),
    }
    if idempotency_key is not None:
        headers["Idempotency-Key"] = idempotency_key
    return headers


def create_payload(
    *,
    title: str = "Instagram reel draft",
    reviewers: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "sourceType": "publication",
        "sourceId": "pub_123",
        "title": title,
        "description": "Needs final approval",
        "reviewerUserIds": reviewers or ["reviewer_1", "reviewer_2"],
    }


async def create_request(
    client: AsyncClient,
    *,
    key: str = "create-1",
    workspace_id: str = "ws_1",
    author_id: str = "author_1",
    reviewers: list[str] | None = None,
) -> Response:
    return await client.post(
        f"/api/v1/workspaces/{workspace_id}/approval-requests",
        headers=auth_headers(
            author_id,
            ["approval:read", "approval:create", "approval:cancel"],
            workspace_id=workspace_id,
            idempotency_key=key,
        ),
        json=create_payload(reviewers=reviewers),
    )
