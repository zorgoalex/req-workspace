from httpx import AsyncClient


async def test_health_and_ready(client: AsyncClient) -> None:
    health = await client.get("/health")
    ready = await client.get("/ready")

    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    assert ready.status_code == 200
    assert ready.json() == {"status": "ready"}


async def test_openapi_contains_only_versioned_business_paths(client: AsyncClient) -> None:
    response = await client.get("/openapi.json")
    paths = response.json()["paths"]

    assert "/health" in paths
    assert "/ready" in paths
    assert "/api/v1/workspaces/{workspace_id}/approval-requests" in paths
    assert not any(path.startswith("/api/") and not path.startswith("/api/v1/") for path in paths)
