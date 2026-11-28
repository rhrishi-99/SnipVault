from __future__ import annotations

import httpx


async def test_health_returns_ok(client: httpx.AsyncClient) -> None:
    response = await client.get("/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_health_is_only_served_under_v1(client: httpx.AsyncClient) -> None:
    response = await client.get("/health")

    assert response.status_code == 404
