"""Share links end to end against real Postgres and Redis."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ShareLink
from tests.integration.conftest import SignUp

Json = dict[str, object]


@pytest.fixture
async def ada(sign_up: SignUp) -> dict[str, str]:
    return await sign_up("ada@example.com")


@pytest.fixture
async def private_snippet(db_client: httpx.AsyncClient, ada: dict[str, str]) -> str:
    body = {"title": "Private notes", "code": "secret = 1", "language": "python"}
    response = await db_client.post("/v1/snippets", json=body, headers=ada)
    return str(response.json()["id"])


async def share(
    client: httpx.AsyncClient, snippet_id: str, headers: dict[str, str], **body: object
) -> httpx.Response:
    return await client.post(f"/v1/snippets/{snippet_id}/share-links", json=body, headers=headers)


async def test_link_gives_anyone_access_to_a_private_snippet(
    db_client: httpx.AsyncClient, ada: dict[str, str], private_snippet: str
) -> None:
    created = await share(db_client, private_snippet, ada, ttl_hours=2)

    assert created.status_code == 201
    link = created.json()
    assert link["url"] == f"/v1/shared/{link['token']}"
    lifetime = datetime.fromisoformat(link["expires_at"]) - datetime.fromisoformat(
        link["created_at"]
    )
    assert lifetime == timedelta(hours=2)

    anonymous = await db_client.get(link["url"])
    assert anonymous.status_code == 200
    assert anonymous.json()["code"] == "secret = 1"
    assert anonymous.json()["views"] == 1
    assert (await db_client.get(f"/v1/snippets/{private_snippet}")).status_code == 404


async def test_only_the_token_hash_is_stored(
    db_client: httpx.AsyncClient,
    db_session: AsyncSession,
    ada: dict[str, str],
    private_snippet: str,
) -> None:
    token = (await share(db_client, private_snippet, ada)).json()["token"]

    stored = await db_session.scalar(select(ShareLink.token_hash))

    assert stored == hashlib.sha256(token.encode()).hexdigest()
    assert token not in str(stored)


async def test_listing_shows_links_without_tokens(
    db_client: httpx.AsyncClient, ada: dict[str, str], private_snippet: str
) -> None:
    await share(db_client, private_snippet, ada)
    await share(db_client, private_snippet, ada)

    links = (await db_client.get(f"/v1/snippets/{private_snippet}/share-links", headers=ada)).json()

    assert len(links) == 2
    assert all("token" not in link for link in links)


async def test_revoked_link_stops_working_and_revoking_is_idempotent(
    db_client: httpx.AsyncClient, ada: dict[str, str], private_snippet: str
) -> None:
    link = (await share(db_client, private_snippet, ada)).json()
    url = f"/v1/snippets/{private_snippet}/share-links/{link['id']}"

    statuses = [(await db_client.delete(url, headers=ada)).status_code for _ in range(2)]

    assert statuses == [204, 204]
    assert (await db_client.get(link["url"])).status_code == 404


async def test_expired_link_looks_like_an_unknown_one(
    db_client: httpx.AsyncClient,
    db_session: AsyncSession,
    ada: dict[str, str],
    private_snippet: str,
) -> None:
    link = (await share(db_client, private_snippet, ada)).json()
    past = datetime.now(UTC) - timedelta(days=2)
    await db_session.execute(
        update(ShareLink).values(created_at=past, expires_at=past + timedelta(hours=1))
    )
    await db_session.commit()

    expired = await db_client.get(link["url"])
    unknown = await db_client.get(f"/v1/shared/{'x' * 43}")

    assert expired.status_code == unknown.status_code == 404
    assert expired.json()["detail"] == unknown.json()["detail"]


async def test_link_dies_with_its_snippet(
    db_client: httpx.AsyncClient, ada: dict[str, str], private_snippet: str
) -> None:
    link = (await share(db_client, private_snippet, ada)).json()

    await db_client.delete(f"/v1/snippets/{private_snippet}", headers=ada)

    assert (await db_client.get(link["url"])).status_code == 404


@pytest.mark.parametrize("ttl_hours", [0, 169])
async def test_lifetime_is_bounded(
    db_client: httpx.AsyncClient, ada: dict[str, str], private_snippet: str, ttl_hours: int
) -> None:
    response = await share(db_client, private_snippet, ada, ttl_hours=ttl_hours)

    assert response.status_code == 422


async def test_only_the_owner_manages_links(
    db_client: httpx.AsyncClient, sign_up: SignUp, ada: dict[str, str], private_snippet: str
) -> None:
    bob = await sign_up("bob@example.com")
    link = (await share(db_client, private_snippet, ada)).json()

    create = await share(db_client, private_snippet, bob)
    listing = await db_client.get(f"/v1/snippets/{private_snippet}/share-links", headers=bob)
    revoke = await db_client.delete(
        f"/v1/snippets/{private_snippet}/share-links/{link['id']}", headers=bob
    )

    assert (create.status_code, listing.status_code, revoke.status_code) == (404, 404, 404)
    assert (await db_client.get(link["url"])).status_code == 200


async def test_revoking_an_unknown_link_is_404(
    db_client: httpx.AsyncClient, ada: dict[str, str], private_snippet: str
) -> None:
    url = f"/v1/snippets/{private_snippet}/share-links/{uuid.uuid4()}"

    assert (await db_client.delete(url, headers=ada)).status_code == 404


@pytest.mark.parametrize("token", ["short", "has spaces in it, quite a lot of them!!", "x" * 101])
async def test_malformed_tokens_are_rejected(db_client: httpx.AsyncClient, token: str) -> None:
    assert (await db_client.get(f"/v1/shared/{token}")).status_code in {404, 422}
