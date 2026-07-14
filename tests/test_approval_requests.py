import asyncio

from httpx import AsyncClient
from sqlalchemy import func, select

from approval_service.database import SessionFactory
from approval_service.models import ApprovalRequest, AuditLog, OutboxEvent
from tests.helpers import auth_headers, create_payload, create_request


async def test_create_get_and_list_request(client: AsyncClient) -> None:
    created = await create_request(client)
    assert created.status_code == 201
    body = created.json()
    assert body["workspaceId"] == "ws_1"
    assert body["status"] == "pending"
    assert body["reviewerUserIds"] == ["reviewer_1", "reviewer_2"]
    assert created.headers["location"].endswith(body["id"])

    read_headers = auth_headers("reader_1", ["approval:read"])
    fetched = await client.get(
        f"/api/v1/workspaces/ws_1/approval-requests/{body['id']}",
        headers=read_headers,
    )
    listed = await client.get(
        "/api/v1/workspaces/ws_1/approval-requests?status=pending&sourceType=publication",
        headers=read_headers,
    )

    assert fetched.status_code == 200
    assert fetched.json() == body
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["items"]] == [body["id"]]
    assert listed.json()["nextCursor"] is None


async def test_pagination_uses_opaque_cursor(client: AsyncClient) -> None:
    first = await create_request(client, key="create-1")
    second = await client.post(
        "/api/v1/workspaces/ws_1/approval-requests",
        headers=auth_headers(
            "author_1",
            ["approval:create"],
            idempotency_key="create-2",
        ),
        json=create_payload(title="Second request"),
    )
    assert first.status_code == second.status_code == 201

    headers = auth_headers("reader_1", ["approval:read"])
    page_one = await client.get(
        "/api/v1/workspaces/ws_1/approval-requests?limit=1",
        headers=headers,
    )
    cursor = page_one.json()["nextCursor"]
    page_two = await client.get(
        "/api/v1/workspaces/ws_1/approval-requests",
        params={"limit": 1, "cursor": cursor},
        headers=headers,
    )

    assert cursor
    assert page_two.status_code == 200
    assert page_one.json()["items"][0]["id"] != page_two.json()["items"][0]["id"]


async def test_workspace_isolation_and_permissions(client: AsyncClient) -> None:
    created = await create_request(client)
    request_id = created.json()["id"]

    missing_action = await client.get(
        f"/api/v1/workspaces/ws_1/approval-requests/{request_id}",
        headers=auth_headers("user_1", ["approval:create"]),
    )
    mismatched_header = await client.get(
        f"/api/v1/workspaces/ws_1/approval-requests/{request_id}",
        headers=auth_headers("user_1", ["approval:read"], workspace_id="ws_2"),
    )
    hidden_from_other_workspace = await client.get(
        f"/api/v1/workspaces/ws_2/approval-requests/{request_id}",
        headers=auth_headers("user_1", ["approval:read"], workspace_id="ws_2"),
    )

    assert missing_action.status_code == 403
    assert mismatched_header.status_code == 403
    assert hidden_from_other_workspace.status_code == 404


async def test_create_is_idempotent_and_writes_audit_and_outbox(client: AsyncClient) -> None:
    first = await create_request(client, key="same-key")
    replay = await create_request(client, key="same-key")

    assert first.status_code == replay.status_code == 201
    assert first.json() == replay.json()
    assert replay.headers["Idempotent-Replayed"] == "true"

    conflict = await client.post(
        "/api/v1/workspaces/ws_1/approval-requests",
        headers=auth_headers(
            "author_1",
            ["approval:create"],
            idempotency_key="same-key",
        ),
        json=create_payload(title="A different payload"),
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "idempotency_key_reused"

    async with SessionFactory() as session:
        requests_count = await session.scalar(select(func.count()).select_from(ApprovalRequest))
        audit_count = await session.scalar(select(func.count()).select_from(AuditLog))
        outbox_count = await session.scalar(select(func.count()).select_from(OutboxEvent))
        event = await session.scalar(select(OutboxEvent))

    assert requests_count == audit_count == outbox_count == 1
    assert event is not None
    assert event.schema_version == 1
    assert "description" not in event.payload
    assert "reason" not in event.payload


async def test_concurrent_create_replay_does_not_duplicate(client: AsyncClient) -> None:
    first, second = await asyncio.gather(
        create_request(client, key="concurrent-same-key"),
        create_request(client, key="concurrent-same-key"),
    )

    assert first.status_code == second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    assert "true" in {
        first.headers.get("Idempotent-Replayed"),
        second.headers.get("Idempotent-Replayed"),
    }

    async with SessionFactory() as session:
        requests_count = await session.scalar(select(func.count()).select_from(ApprovalRequest))
    assert requests_count == 1


async def test_validation_rejects_duplicate_reviewers_and_missing_key(client: AsyncClient) -> None:
    duplicate_reviewers = await client.post(
        "/api/v1/workspaces/ws_1/approval-requests",
        headers=auth_headers(
            "author_1",
            ["approval:create"],
            idempotency_key="duplicates",
        ),
        json=create_payload(reviewers=["reviewer_1", "reviewer_1"]),
    )
    missing_key = await client.post(
        "/api/v1/workspaces/ws_1/approval-requests",
        headers=auth_headers("author_1", ["approval:create"]),
        json=create_payload(),
    )

    assert duplicate_reviewers.status_code == 422
    assert duplicate_reviewers.json()["error"]["code"] == "validation_error"
    assert missing_key.status_code == 400
    assert missing_key.json()["error"]["code"] == "idempotency_key_required"


async def test_validation_does_not_echo_sensitive_input(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/workspaces/ws_1/approval-requests",
        headers=auth_headers(
            "author_1",
            ["approval:create"],
            idempotency_key="safe-validation",
        ),
        json=create_payload(reviewers=["private-person@example.com"]),
    )

    assert response.status_code == 422
    assert "private-person@example.com" not in response.text
