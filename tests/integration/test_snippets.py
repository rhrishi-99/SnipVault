"""Snippets API end to end against a real Postgres."""

from __future__ import annotations

import asyncio
import base64
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.domain import CODE_MAX_BYTES, Visibility
from app.db.models import Snippet, Tag, User, snippet_tags
from app.main import create_app
from app.services.pagination import newest_first_page
from tests.integration.conftest import TEST_PASSWORD, SignUp

Json = dict[str, object]


def snippet_body(**overrides: object) -> Json:
    body: Json = {
        "title": "Binary search",
        "code": "def bsearch(xs, x):\n    ...",
        "language": "python",
        "tags": ["algorithms"],
    }
    body.update(overrides)
    return body


async def create(client: httpx.AsyncClient, headers: dict[str, str], **overrides: object) -> Json:
    response = await client.post("/v1/snippets", json=snippet_body(**overrides), headers=headers)
    assert response.status_code == 201, response.text
    created: Json = response.json()
    return created


@pytest.fixture
async def ada(sign_up: SignUp) -> dict[str, str]:
    return await sign_up("ada@example.com")


@pytest.fixture
async def bob(sign_up: SignUp) -> dict[str, str]:
    return await sign_up("bob@example.com")


# ------------------------------------------------------------------ create


async def test_create_normalizes_input(db_client: httpx.AsyncClient, ada: dict[str, str]) -> None:
    created = await create(
        db_client,
        ada,
        title="  Binary search  ",
        language="Python",
        tags=["Algorithms", "search", "algorithms"],
    )

    assert created["title"] == "Binary search"
    assert created["language"] == "python"
    assert created["tags"] == ["algorithms", "search"]
    assert created["visibility"] == "private"
    assert created["views"] == 0
    assert created["code"] == "def bsearch(xs, x):\n    ..."


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"title": "   "}, id="blank-title"),
        pytest.param({"code": ""}, id="empty-code"),
        pytest.param({"code": "é" * (CODE_MAX_BYTES // 2 + 1)}, id="code-over-100kb-in-bytes"),
        pytest.param({"language": "py thon"}, id="bad-language"),
        pytest.param({"tags": [f"t{i}" for i in range(11)]}, id="too-many-tags"),
        pytest.param({"tags": ["no spaces"]}, id="bad-tag"),
        pytest.param({"visibility": "secret"}, id="bad-visibility"),
        pytest.param({"owner_id": str(uuid.uuid4())}, id="unknown-field"),
    ],
)
async def test_create_rejects_invalid_input(
    db_client: httpx.AsyncClient, ada: dict[str, str], overrides: Json
) -> None:
    response = await db_client.post("/v1/snippets", json=snippet_body(**overrides), headers=ada)

    assert response.status_code == 422


async def test_create_requires_login(db_client: httpx.AsyncClient) -> None:
    response = await db_client.post("/v1/snippets", json=snippet_body())

    assert response.status_code == 401


async def test_tags_are_shared_between_snippets(
    db_client: httpx.AsyncClient, db_session: AsyncSession, ada: dict[str, str]
) -> None:
    await create(db_client, ada, tags=["shared", "one"])
    await create(db_client, ada, tags=["shared", "two"])

    wanted = ["one", "shared", "two"]
    names = (await db_session.scalars(select(Tag.name).where(Tag.name.in_(wanted)))).all()
    assert sorted(names) == wanted  # one row per name, even though "shared" was used twice


# ------------------------------------------------------------------ read and views


async def test_owner_reads_private_snippet_and_each_read_counts(
    db_client: httpx.AsyncClient, ada: dict[str, str]
) -> None:
    snippet = await create(db_client, ada)
    url = f"/v1/snippets/{snippet['id']}"

    views = [(await db_client.get(url, headers=ada)).json()["views"] for _ in range(3)]

    assert views == [1, 2, 3]


@pytest.mark.parametrize("as_bob", [True, False], ids=["other-user", "anonymous"])
async def test_private_snippet_is_invisible_to_others_and_not_counted(
    db_client: httpx.AsyncClient, ada: dict[str, str], bob: dict[str, str], as_bob: bool
) -> None:
    snippet = await create(db_client, ada)
    url = f"/v1/snippets/{snippet['id']}"

    response = await db_client.get(url, headers=bob if as_bob else {})

    assert response.status_code == 404
    assert (await db_client.get(url, headers=ada)).json()["views"] == 1


async def test_public_snippet_is_readable_anonymously(
    db_client: httpx.AsyncClient, ada: dict[str, str]
) -> None:
    snippet = await create(db_client, ada, visibility="public")

    response = await db_client.get(f"/v1/snippets/{snippet['id']}")

    assert response.status_code == 200
    assert response.json()["views"] == 1


async def test_bad_token_is_rejected_not_treated_as_anonymous(
    db_client: httpx.AsyncClient, ada: dict[str, str]
) -> None:
    snippet = await create(db_client, ada, visibility="public")

    response = await db_client.get(
        f"/v1/snippets/{snippet['id']}", headers={"Authorization": "Bearer garbage"}
    )

    assert response.status_code == 401


async def test_unknown_snippet_is_404(db_client: httpx.AsyncClient, ada: dict[str, str]) -> None:
    response = await db_client.get(f"/v1/snippets/{uuid.uuid4()}", headers=ada)

    assert response.status_code == 404


@pytest.fixture
async def committed_client(db_settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """A client whose requests each get their own real session and transaction."""
    app = create_app(db_settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client
        async with app.state.sessionmaker() as session:
            await session.execute(delete(User).where(User.email.like("concurrent-%")))
            await session.commit()


async def test_concurrent_views_are_never_lost(committed_client: httpx.AsyncClient) -> None:
    # A read-modify-write counter (SELECT views; UPDATE views = old + 1) loses
    # updates under concurrency. `views = views + 1` in one UPDATE can't.
    credentials = {
        "email": f"concurrent-{uuid.uuid4().hex[:8]}@example.com",
        "password": TEST_PASSWORD,
    }
    await committed_client.post("/v1/auth/register", json=credentials)
    token = (await committed_client.post("/v1/auth/login", json=credentials)).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    # No tags: this test commits for real, and tags outlive the snippets that used them.
    snippet = await create(committed_client, headers, visibility="public", tags=[])
    url = f"/v1/snippets/{snippet['id']}"

    responses = await asyncio.gather(*(committed_client.get(url) for _ in range(25)))

    assert {r.status_code for r in responses} == {200}
    assert (await committed_client.get(url)).json()["views"] == 26


# ------------------------------------------------------------------ list own


async def collect_pages(
    client: httpx.AsyncClient, url: str, headers: dict[str, str], limit: int
) -> list[list[Json]]:
    pages: list[list[Json]] = []
    cursor: str | None = None
    while True:
        params: dict[str, str | int] = {"limit": limit} | ({"cursor": cursor} if cursor else {})
        body = (await client.get(url, params=params, headers=headers)).json()
        pages.append(body["items"])
        cursor = body["next_cursor"]
        if cursor is None:
            return pages


async def test_list_pages_through_own_snippets_newest_first(
    db_client: httpx.AsyncClient, ada: dict[str, str], bob: dict[str, str]
) -> None:
    titles = [f"Snippet {i}" for i in range(5)]
    for title in titles:
        await create(db_client, ada, title=title)
    await create(db_client, bob, title="Bob's")

    pages = await collect_pages(db_client, "/v1/snippets", ada, limit=2)

    assert [[item["title"] for item in page] for page in pages] == [
        ["Snippet 4", "Snippet 3"],
        ["Snippet 2", "Snippet 1"],
        ["Snippet 0"],
    ]
    assert all("code" not in item for page in pages for item in page)


async def test_pagination_is_stable_when_timestamps_tie(
    db_client: httpx.AsyncClient, db_session: AsyncSession, ada: dict[str, str]
) -> None:
    for i in range(4):
        await create(db_client, ada, title=f"Tied {i}")
    tie = datetime(2026, 1, 1, tzinfo=UTC)
    await db_session.execute(update(Snippet).values(created_at=tie))
    await db_session.commit()

    pages = await collect_pages(db_client, "/v1/snippets", ada, limit=1)

    ids = [item["id"] for page in pages for item in page]
    assert len(ids) == 4
    assert len(set(ids)) == 4  # every row exactly once: the id breaks the tie


async def test_list_filters_by_tag_and_language(
    db_client: httpx.AsyncClient, ada: dict[str, str]
) -> None:
    await create(db_client, ada, title="py-algo", language="python", tags=["algorithms"])
    await create(db_client, ada, title="go-algo", language="go", tags=["algorithms"])
    await create(db_client, ada, title="py-web", language="python", tags=["web"])

    async def titles(**params: str) -> list[object]:
        body = (await db_client.get("/v1/snippets", params=params, headers=ada)).json()
        return sorted(item["title"] for item in body["items"])

    assert await titles(tag="algorithms") == ["go-algo", "py-algo"]
    assert await titles(language="Python") == ["py-algo", "py-web"]
    assert await titles(tag="algorithms", language="go") == ["go-algo"]
    assert await titles(tag="nothing") == []


@pytest.mark.parametrize(
    "params",
    [{"cursor": "not-a-cursor"}, {"cursor": "eyJ0IjogIm5vcGUifQ"}],
    ids=["garbage", "valid-base64-bad-content"],
)
async def test_invalid_cursor_is_400(
    db_client: httpx.AsyncClient, ada: dict[str, str], params: dict[str, str]
) -> None:
    response = await db_client.get("/v1/snippets", params=params, headers=ada)

    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid cursor"


@pytest.mark.parametrize("limit", [0, 101])
async def test_limit_is_bounded(
    db_client: httpx.AsyncClient, ada: dict[str, str], limit: int
) -> None:
    response = await db_client.get("/v1/snippets", params={"limit": limit}, headers=ada)

    assert response.status_code == 422


# ------------------------------------------------------------------ public feed


async def test_public_feed_shows_only_public_snippets_from_everyone(
    db_client: httpx.AsyncClient, ada: dict[str, str], bob: dict[str, str]
) -> None:
    await create(db_client, ada, title="ada public", visibility="public")
    await create(db_client, ada, title="ada private")
    await create(db_client, bob, title="bob public", visibility="public")

    pages = await collect_pages(db_client, "/v1/public/snippets", {}, limit=1)

    assert [item["title"] for page in pages for item in page] == ["bob public", "ada public"]


# ------------------------------------------------------------------ update


async def test_partial_update_changes_only_given_fields(
    db_client: httpx.AsyncClient, ada: dict[str, str]
) -> None:
    snippet = await create(db_client, ada, description="old", tags=["a", "b"])

    response = await db_client.patch(
        f"/v1/snippets/{snippet['id']}",
        json={"title": "New title", "description": None, "tags": ["c"]},
        headers=ada,
    )

    assert response.status_code == 200
    updated = response.json()
    assert updated["title"] == "New title"
    assert updated["description"] is None
    assert updated["tags"] == ["c"]
    assert updated["code"] == snippet["code"]
    assert updated["updated_at"] > snippet["updated_at"]


@pytest.mark.parametrize("field", ["title", "code", "language", "tags", "visibility"])
async def test_update_rejects_null_for_required_fields(
    db_client: httpx.AsyncClient, ada: dict[str, str], field: str
) -> None:
    snippet = await create(db_client, ada)

    response = await db_client.patch(
        f"/v1/snippets/{snippet['id']}", json={field: None}, headers=ada
    )

    assert response.status_code == 422


@pytest.mark.parametrize("method", ["patch", "delete"])
@pytest.mark.parametrize(
    ("visibility", "status"), [("public", 403), ("private", 404)], ids=["public", "private"]
)
async def test_only_owner_can_change_or_delete(
    db_client: httpx.AsyncClient,
    ada: dict[str, str],
    bob: dict[str, str],
    method: str,
    visibility: str,
    status: int,
) -> None:
    snippet = await create(db_client, ada, visibility=visibility)
    url = f"/v1/snippets/{snippet['id']}"

    if method == "patch":
        response = await db_client.patch(url, json={"title": "pwned"}, headers=bob)
    else:
        response = await db_client.delete(url, headers=bob)

    assert response.status_code == status
    assert (await db_client.get(url, headers=ada)).json()["title"] == "Binary search"


# ------------------------------------------------------------------ delete


async def test_delete_removes_snippet_and_its_tag_links(
    db_client: httpx.AsyncClient, db_session: AsyncSession, ada: dict[str, str]
) -> None:
    snippet = await create(db_client, ada, tags=["keep-me"])
    url = f"/v1/snippets/{snippet['id']}"

    assert (await db_client.delete(url, headers=ada)).status_code == 204

    assert (await db_client.get(url, headers=ada)).status_code == 404
    assert await db_session.scalar(select(func.count()).select_from(snippet_tags)) == 0
    # Tags are shared between snippets, so the tag itself is kept.
    assert await db_session.scalar(select(Tag.id).where(Tag.name == "keep-me")) is not None


# ------------------------------------------------------------------ indexes


async def explain(session: AsyncSession, statement: object) -> str:
    compiled = statement.compile(  # type: ignore[attr-defined]
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
    )
    await session.execute(text("SET LOCAL enable_seqscan = off"))
    rows = await session.execute(text(f"EXPLAIN {compiled}"))
    return "\n".join(row[0] for row in rows)


async def test_public_feed_query_can_use_the_partial_index(db_session: AsyncSession) -> None:
    statement = newest_first_page(
        select(Snippet).where(Snippet.visibility == Visibility.PUBLIC), cursor=None, limit=20
    )

    assert "ix_snippets_public_created_at_id" in await explain(db_session, statement)


async def test_own_list_query_can_use_the_owner_index(db_session: AsyncSession) -> None:
    statement = newest_first_page(
        select(Snippet).where(Snippet.owner_id == uuid.uuid4()), cursor=None, limit=20
    )

    assert "ix_snippets_owner_id_created_at_id" in await explain(db_session, statement)


async def test_making_a_snippet_public_and_private_again(
    db_client: httpx.AsyncClient, ada: dict[str, str]
) -> None:
    snippet = await create(db_client, ada)
    url = f"/v1/snippets/{snippet['id']}"

    published = await db_client.patch(
        url, json={"visibility": "public", "code": "print(1)", "language": "Go"}, headers=ada
    )
    anonymous_while_public = await db_client.get(url)
    await db_client.patch(url, json={"visibility": "private"}, headers=ada)
    anonymous_while_private = await db_client.get(url)

    assert (published.json()["code"], published.json()["language"]) == ("print(1)", "go")
    assert anonymous_while_public.status_code == 200
    assert anonymous_while_private.status_code == 404


async def test_cursor_with_naive_timestamp_is_400(
    db_client: httpx.AsyncClient, ada: dict[str, str]
) -> None:
    raw = json.dumps({"t": "2026-01-01T00:00:00", "id": str(uuid.uuid4())}).encode()
    cursor = base64.urlsafe_b64encode(raw).decode().rstrip("=")

    response = await db_client.get("/v1/snippets", params={"cursor": cursor}, headers=ada)

    assert response.status_code == 400


async def test_viewing_does_not_change_updated_at(
    db_client: httpx.AsyncClient, ada: dict[str, str]
) -> None:
    # Regression: the model's `onupdate` also fired for the view-count UPDATE,
    # so merely reading a snippet changed its "last edited" time.
    snippet = await create(db_client, ada)
    url = f"/v1/snippets/{snippet['id']}"

    first = (await db_client.get(url, headers=ada)).json()
    second = (await db_client.get(url, headers=ada)).json()

    assert second["views"] == first["views"] + 1
    assert first["updated_at"] == snippet["updated_at"]
    assert second["updated_at"] == snippet["updated_at"]
