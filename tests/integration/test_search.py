"""Autocomplete against real Postgres and Redis."""

from __future__ import annotations

import httpx
import pytest

from app.core.config import Settings
from app.core.metrics import registry
from tests.integration.conftest import MakeApp, SignUp

Json = dict[str, object]


async def suggest(client: httpx.AsyncClient, q: str, **params: object) -> list[Json]:
    response = await client.get("/v1/search/suggest", params={"q": q, **params})
    assert response.status_code == 200, response.text
    suggestions: list[Json] = response.json()["suggestions"]
    return suggestions


@pytest.fixture
async def ada(sign_up: SignUp) -> dict[str, str]:
    return await sign_up("ada@example.com")


async def add(
    client: httpx.AsyncClient, headers: dict[str, str], title: str, **extra: object
) -> str:
    body = {"code": "...", "language": "python", "visibility": "public", "title": title, **extra}
    response = await client.post("/v1/snippets", json=body, headers=headers)
    assert response.status_code == 201
    return f"/v1/snippets/{response.json()['id']}"


async def test_suggests_public_titles_and_tags_by_prefix(
    db_client: httpx.AsyncClient, ada: dict[str, str]
) -> None:
    await add(db_client, ada, "Binary search", tags=["binary-trees", "search"])
    await add(db_client, ada, "Bitmask tricks")
    await add(db_client, ada, "Binge watching", visibility="private")

    # Alphabetical, case-insensitive: "binary search" sorts before "binary-trees"
    # because a space comes before a hyphen.
    assert await suggest(db_client, "BI") == [
        {"text": "Binary search", "kind": "title"},
        {"text": "binary-trees", "kind": "tag"},
        {"text": "Bitmask tricks", "kind": "title"},
    ]


async def test_respects_limit(db_client: httpx.AsyncClient, ada: dict[str, str]) -> None:
    for i in range(5):
        await add(db_client, ada, f"Sort {i}")

    assert len(await suggest(db_client, "sort", limit=3)) == 3


async def test_blank_query_suggests_nothing(
    db_client: httpx.AsyncClient, ada: dict[str, str]
) -> None:
    await add(db_client, ada, "Anything")

    assert await suggest(db_client, "   ") == []


@pytest.mark.parametrize("params", [{"q": ""}, {"q": "a", "limit": 21}, {}])
async def test_validates_parameters(db_client: httpx.AsyncClient, params: Json) -> None:
    response = await db_client.get("/v1/search/suggest", params=params)

    assert response.status_code == 422


async def test_index_follows_creates_edits_and_deletes(
    db_client: httpx.AsyncClient, ada: dict[str, str]
) -> None:
    url = await add(db_client, ada, "Heap sort")
    assert await suggest(db_client, "heap") == [{"text": "Heap sort", "kind": "title"}]

    await db_client.patch(url, json={"title": "Heapify"}, headers=ada)
    assert await suggest(db_client, "heap") == [{"text": "Heapify", "kind": "title"}]

    await db_client.patch(url, json={"visibility": "private"}, headers=ada)
    assert await suggest(db_client, "heap") == []

    await db_client.patch(url, json={"visibility": "public"}, headers=ada)
    await db_client.delete(url, headers=ada)
    assert await suggest(db_client, "heap") == []


async def test_other_processes_see_changes_through_the_redis_version(
    db_client: httpx.AsyncClient,
    make_db_app: MakeApp,
    db_settings: Settings,
    ada: dict[str, str],
) -> None:
    transport = httpx.ASGITransport(app=make_db_app(db_settings))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as process_b:
        assert await suggest(process_b, "merge") == []  # B builds its index now

        await add(db_client, ada, "Merge sort")  # written through process A

        assert await suggest(process_b, "merge") == [{"text": "Merge sort", "kind": "title"}]


async def test_unchanged_index_is_not_rebuilt(
    db_client: httpx.AsyncClient, ada: dict[str, str]
) -> None:
    await add(db_client, ada, "Radix sort")
    await suggest(db_client, "r")  # rebuild after the write
    before = registry.get_sample_value("snipvault_search_index_rebuilds_total")

    for _ in range(3):
        await suggest(db_client, "ra")

    assert registry.get_sample_value("snipvault_search_index_rebuilds_total") == before


async def test_private_writes_do_not_trigger_rebuilds(
    db_client: httpx.AsyncClient, ada: dict[str, str]
) -> None:
    await suggest(db_client, "x")
    before = registry.get_sample_value("snipvault_search_index_rebuilds_total")

    await add(db_client, ada, "Secret", visibility="private")
    await suggest(db_client, "x")

    assert registry.get_sample_value("snipvault_search_index_rebuilds_total") == before
