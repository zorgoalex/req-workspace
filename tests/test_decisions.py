import asyncio

from httpx import AsyncClient
from sqlalchemy import func, select

from approval_service.database import SessionFactory
from approval_service.models import AuditLog, OutboxEvent
from tests.helpers import auth_headers, create_request


async def test_assigned_reviewer_approves_and_first_decision_wins(client: AsyncClient) -> None:
    created = await create_request(client)
    request_id = created.json()["id"]

    approved = await client.post(
        f"/api/v1/workspaces/ws_1/approval-requests/{request_id}/approve",
        headers=auth_headers(
            "reviewer_1",
            ["approval:read", "approval:decide", "approval:cancel"],
            idempotency_key="approve-1",
        ),
        json={"comment": "Approved"},
    )
    replay = await client.post(
        f"/api/v1/workspaces/ws_1/approval-requests/{request_id}/approve",
        headers=auth_headers(
            "reviewer_1",
            ["approval:decide"],
            idempotency_key="approve-1",
        ),
        json={"comment": "Approved"},
    )
    rejected_after_final = await client.post(
        f"/api/v1/workspaces/ws_1/approval-requests/{request_id}/reject",
        headers=auth_headers(
            "reviewer_2",
            ["approval:decide"],
            idempotency_key="reject-1",
        ),
        json={"reason": "Changed my mind"},
    )

    assert approved.status_code == replay.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["decisionComment"] == "Approved"
    assert replay.headers["Idempotent-Replayed"] == "true"
    assert rejected_after_final.status_code == 409

    async with SessionFactory() as session:
        audit_count = await session.scalar(select(func.count()).select_from(AuditLog))
        outbox_count = await session.scalar(select(func.count()).select_from(OutboxEvent))
    assert audit_count == outbox_count == 2


async def test_non_reviewer_cannot_decide(client: AsyncClient) -> None:
    created = await create_request(client)
    request_id = created.json()["id"]

    response = await client.post(
        f"/api/v1/workspaces/ws_1/approval-requests/{request_id}/approve",
        headers=auth_headers(
            "stranger",
            ["approval:decide"],
            idempotency_key="stranger-approve",
        ),
        json={"comment": "Approved"},
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "reviewer_required"


async def test_author_and_reviewer_can_cancel_but_unrelated_user_cannot(
    client: AsyncClient,
) -> None:
    first = await create_request(client, key="create-author-cancel")
    author_cancel = await client.post(
        f"/api/v1/workspaces/ws_1/approval-requests/{first.json()['id']}/cancel",
        headers=auth_headers(
            "author_1",
            ["approval:cancel"],
            idempotency_key="author-cancel",
        ),
        json={"reason": "Draft was removed"},
    )
    assert author_cancel.status_code == 200
    assert author_cancel.json()["status"] == "cancelled"

    second = await create_request(client, key="create-reviewer-cancel")
    reviewer_cancel = await client.post(
        f"/api/v1/workspaces/ws_1/approval-requests/{second.json()['id']}/cancel",
        headers=auth_headers(
            "reviewer_1",
            ["approval:cancel"],
            idempotency_key="reviewer-cancel",
        ),
        json={"reason": "Source is obsolete"},
    )
    assert reviewer_cancel.status_code == 200

    third = await create_request(client, key="create-stranger-cancel")
    stranger_cancel = await client.post(
        f"/api/v1/workspaces/ws_1/approval-requests/{third.json()['id']}/cancel",
        headers=auth_headers(
            "stranger",
            ["approval:cancel"],
            idempotency_key="stranger-cancel",
        ),
        json={"reason": "No access"},
    )
    assert stranger_cancel.status_code == 403
    assert stranger_cancel.json()["error"]["code"] == "cancel_actor_required"


async def test_concurrent_decisions_have_single_winner(client: AsyncClient) -> None:
    created = await create_request(client)
    request_id = created.json()["id"]

    approve_call = client.post(
        f"/api/v1/workspaces/ws_1/approval-requests/{request_id}/approve",
        headers=auth_headers(
            "reviewer_1",
            ["approval:decide"],
            idempotency_key="race-approve",
        ),
        json={"comment": "Approved"},
    )
    reject_call = client.post(
        f"/api/v1/workspaces/ws_1/approval-requests/{request_id}/reject",
        headers=auth_headers(
            "reviewer_2",
            ["approval:decide"],
            idempotency_key="race-reject",
        ),
        json={"reason": "Rejected"},
    )

    approve, reject = await asyncio.gather(approve_call, reject_call)
    assert sorted([approve.status_code, reject.status_code]) == [200, 409]

    read = await client.get(
        f"/api/v1/workspaces/ws_1/approval-requests/{request_id}",
        headers=auth_headers("reader_1", ["approval:read"]),
    )
    assert read.json()["status"] in {"approved", "rejected"}
