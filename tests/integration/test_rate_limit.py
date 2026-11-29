"""Rate limiting through the real app."""

from __future__ import annotations

import httpx
import pytest
from fastapi import Depends, FastAPI

from app.core.errors import PROBLEM_JSON
from app.core.metrics import registry
from app.core.rate_limit import UNKNOWN_CLIENT, client_key, rate_limit
from tests.integration.conftest import SignUp


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    @app.get(
        "/test/limited", dependencies=[Depends(rate_limit("test", capacity=3, per_seconds=60))]
    )
    async def limited() -> dict[str, bool]:
        return {"ok": True}

    return app


async def test_allows_burst_then_rejects_with_429_problem(client: httpx.AsyncClient) -> None:
    statuses = [(await client.get("/test/limited")).status_code for _ in range(3)]
    rejected = await client.get("/test/limited")

    assert statuses == [200, 200, 200]
    assert rejected.status_code == 429
    assert rejected.headers["content-type"] == PROBLEM_JSON
    # 3 per 60 s refills one token every 20 s.
    assert rejected.headers["retry-after"] == "20"
    assert rejected.json()["detail"] == "Too many requests. Retry in 20 seconds."


async def test_counts_rejections_by_limiter(client: httpx.AsyncClient) -> None:
    before = registry.get_sample_value("snipvault_ratelimit_rejections_total", {"limiter": "test"})

    for _ in range(5):
        await client.get("/test/limited")

    after = registry.get_sample_value("snipvault_ratelimit_rejections_total", {"limiter": "test"})
    assert after == (before or 0.0) + 2


async def test_each_app_has_its_own_limiters(app: FastAPI, client: httpx.AsyncClient) -> None:
    # A fresh app (as in every other test) starts with full buckets.
    for _ in range(3):
        await client.get("/test/limited")

    assert set(app.state.rate_limiters) == {"test"}


async def test_metrics_endpoint_is_rate_limited(client: httpx.AsyncClient) -> None:
    statuses = {(await client.get("/metrics")).status_code for _ in range(31)}

    assert statuses == {200, 429}


async def test_health_is_never_rate_limited(client: httpx.AsyncClient) -> None:
    statuses = {(await client.get("/v1/health")).status_code for _ in range(200)}

    assert statuses == {200}


def test_client_key_falls_back_when_client_unknown() -> None:
    class NoClient:
        client = None

    assert client_key(NoClient()) == UNKNOWN_CLIENT  # type: ignore[arg-type]  # duck-typed Request


# ------------------------------------------------------------------ per-user limits


async def test_authenticated_writes_are_limited_per_user_not_per_ip(
    db_client: httpx.AsyncClient, sign_up: SignUp
) -> None:
    ada = await sign_up("ada@example.com")
    bob = await sign_up("bob@example.com")  # same client IP as ada in this test
    body = {"title": "t", "code": "x", "language": "python"}

    # The bucket holds 60 and refills at 1/s, so how many extra requests slip
    # through depends on test speed. What must hold either way: the first 60
    # all succeed, and a 429 follows within a few more.
    statuses: list[int] = []
    while 429 not in statuses and len(statuses) < 90:
        response = await db_client.post("/v1/snippets", json=body, headers=ada)
        statuses.append(response.status_code)
    bob_status = (await db_client.post("/v1/snippets", json=body, headers=bob)).status_code

    assert statuses[:60] == [201] * 60
    assert statuses[-1] == 429
    assert bob_status == 201  # bob has his own budget despite sharing ada's IP


async def test_user_limit_rejects_unauthenticated_requests_with_401(
    db_client: httpx.AsyncClient,
) -> None:
    response = await db_client.get("/v1/users/me")

    assert response.status_code == 401
