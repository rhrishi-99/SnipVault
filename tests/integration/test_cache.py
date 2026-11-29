"""Two-tier snippet cache, against real Postgres and Redis.

"Two processes" are simulated with two app instances: each has its own L1
(in-process LRU) and they share Redis (L2) and the database.
"""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from redis.asyncio import Redis

from app.core.config import Settings
from app.core.metrics import registry
from app.services.cache import SnippetContent
from tests.conftest import UNREACHABLE_REDIS_URL
from tests.integration.conftest import MakeApp, SignUp


def lookups(tier: str, result: str) -> float:
    labels = {"tier": tier, "result": result}
    return registry.get_sample_value("snipvault_cache_lookups_total", labels) or 0.0


def client_for(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.fixture
async def snippet_url(db_client: httpx.AsyncClient, sign_up: SignUp) -> str:
    headers = await sign_up("ada@example.com")
    body = {
        "title": "Quicksort",
        "code": "def qs(xs): ...",
        "language": "python",
        "visibility": "public",
    }
    response = await db_client.post("/v1/snippets", json=body, headers=headers)
    return f"/v1/snippets/{response.json()['id']}"


@pytest.fixture
async def ada_headers(db_client: httpx.AsyncClient) -> dict[str, str]:
    credentials = {"email": "ada@example.com", "password": "correct horse battery staple"}
    token = (await db_client.post("/v1/auth/login", json=credentials)).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def test_repeat_views_hit_l1_and_still_count(
    db_client: httpx.AsyncClient, snippet_url: str
) -> None:
    first = await db_client.get(snippet_url)  # miss: loaded from Postgres, cached
    hits_before = lookups("l1", "hit")

    second = await db_client.get(snippet_url)

    assert lookups("l1", "hit") == hits_before + 1
    assert second.json() | {"views": 0} == first.json() | {"views": 0}
    assert second.json()["views"] == first.json()["views"] + 1  # never cached


async def test_another_process_is_served_from_redis(
    db_client: httpx.AsyncClient, make_db_app: MakeApp, db_settings: Settings, snippet_url: str
) -> None:
    await db_client.get(snippet_url)  # process A fills L1 and Redis
    l2_hits_before = lookups("l2", "hit")

    async with client_for(make_db_app(db_settings)) as process_b:  # empty L1
        response = await process_b.get(snippet_url)

    assert response.status_code == 200
    assert lookups("l2", "hit") == l2_hits_before + 1


async def test_edit_in_another_process_is_never_served_stale(
    db_client: httpx.AsyncClient,
    make_db_app: MakeApp,
    db_settings: Settings,
    snippet_url: str,
    ada_headers: dict[str, str],
) -> None:
    await db_client.get(snippet_url)  # process A now holds the old version in its L1
    async with client_for(make_db_app(db_settings)) as process_b:
        edit = await process_b.patch(
            snippet_url, json={"title": "Quicksort v2"}, headers=ada_headers
        )
        assert edit.status_code == 200
    stale_before = lookups("l1", "stale")

    response = await db_client.get(snippet_url)  # process A, whose L1 wasn't invalidated

    assert response.json()["title"] == "Quicksort v2"
    assert lookups("l1", "stale") == stale_before + 1


async def test_outdated_redis_entry_is_rejected(
    db_client: httpx.AsyncClient,
    db_settings: Settings,
    make_db_app: MakeApp,
    snippet_url: str,
    ada_headers: dict[str, str],
) -> None:
    # Simulate an invalidation that never reached Redis: put the old version back.
    old = (await db_client.get(snippet_url)).json()
    redis = Redis.from_url(db_settings.redis_url.get_secret_value(), decode_responses=True)
    key = f"snipvault:snippet:{old['id']}"
    stale_entry = await redis.get(key)
    await db_client.patch(snippet_url, json={"title": "Quicksort v2"}, headers=ada_headers)
    assert stale_entry is not None
    await redis.set(key, stale_entry)
    await redis.aclose()
    l2_stale_before = lookups("l2", "stale")

    async with client_for(make_db_app(db_settings)) as process_b:
        response = await process_b.get(snippet_url)

    assert response.json()["title"] == "Quicksort v2"
    assert lookups("l2", "stale") == l2_stale_before + 1


async def test_delete_removes_the_cached_copy(
    db_client: httpx.AsyncClient,
    db_settings: Settings,
    snippet_url: str,
    ada_headers: dict[str, str],
) -> None:
    snippet_id = (await db_client.get(snippet_url)).json()["id"]

    await db_client.delete(snippet_url, headers=ada_headers)

    redis = Redis.from_url(db_settings.redis_url.get_secret_value())
    assert await redis.exists(f"snipvault:snippet:{snippet_id}") == 0
    await redis.aclose()
    assert (await db_client.get(snippet_url)).status_code == 404


async def test_private_snippet_stays_private_even_when_cached(
    db_client: httpx.AsyncClient, snippet_url: str, ada_headers: dict[str, str]
) -> None:
    await db_client.get(snippet_url)  # cached while public
    await db_client.patch(snippet_url, json={"visibility": "private"}, headers=ada_headers)

    # The visibility check runs in Postgres before the cache is consulted.
    assert (await db_client.get(snippet_url)).status_code == 404


async def test_cached_content_round_trips_through_json(
    db_client: httpx.AsyncClient, snippet_url: str
) -> None:
    body = (await db_client.get(snippet_url)).json()
    redis_free = SnippetContent.from_json(SnippetContent.from_json(_content_json(body)).to_json())

    assert str(redis_free.id) == body["id"]
    assert redis_free.tags == tuple(body["tags"])


def _content_json(body: dict[str, object]) -> str:
    return json.dumps({k: v for k, v in body.items() if k != "views"})


# ------------------------------------------------------------------ Redis outage


@pytest.fixture
def no_redis_settings(db_settings: Settings) -> Settings:
    return db_settings.model_copy(update={"redis_url": SecretStr(UNREACHABLE_REDIS_URL)})


async def test_app_keeps_working_when_redis_is_down(
    make_db_app: MakeApp, no_redis_settings: Settings, sign_up: SignUp
) -> None:
    errors_before = (
        registry.get_sample_value("snipvault_redis_errors_total", {"operation": "get"}) or 0.0
    )
    headers = await sign_up("ada@example.com")

    async with client_for(make_db_app(no_redis_settings)) as client:
        body = {
            "title": "Works offline",
            "code": "x = 1",
            "language": "python",
            "visibility": "public",
        }
        created = await client.post("/v1/snippets", json=body, headers=headers)
        url = f"/v1/snippets/{created.json()['id']}"
        views = [(await client.get(url)).status_code for _ in range(2)]
        edited = await client.patch(url, json={"title": "Still works"}, headers=headers)
        suggestions = await client.get("/v1/search/suggest", params={"q": "still"})

    assert created.status_code == 201
    assert views == [200, 200]
    assert edited.json()["title"] == "Still works"
    assert suggestions.json()["suggestions"] == [{"text": "Still works", "kind": "title"}]
    errors_after = registry.get_sample_value("snipvault_redis_errors_total", {"operation": "get"})
    assert errors_after is not None
    assert errors_after > errors_before
