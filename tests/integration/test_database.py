"""Schema behaviour against a real Postgres: migrations, constraints, cascades."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi import Depends, FastAPI
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.models import (
    CODE_MAX_BYTES,
    Base,
    ShareLink,
    Snippet,
    Tag,
    User,
    Visibility,
    snippet_tags,
)
from app.db.session import get_session
from app.main import create_app


def make_user(email: str = "dev@example.com") -> User:
    return User(email=email, password_hash="argon2-hash-placeholder")


def make_snippet(owner: User, **overrides: object) -> Snippet:
    fields: dict[str, object] = {
        "title": "Binary search",
        "code": "def bsearch(xs, x): ...",
        "language": "python",
    }
    fields.update(overrides)
    return Snippet(owner=owner, **fields)


# ------------------------------------------------------------------ migrations


def test_models_and_migrations_are_in_sync(alembic_config: Config, migrated_db: str) -> None:
    # Fails if a model changed without a migration (same as `alembic check`).
    command.check(alembic_config)


def test_migrations_are_reversible(alembic_config: Config, migrated_db: str) -> None:
    command.downgrade(alembic_config, "base")
    command.upgrade(alembic_config, "head")


# ------------------------------------------------------------------ defaults


async def test_new_snippet_defaults(db_session: AsyncSession) -> None:
    snippet = make_snippet(make_user())
    db_session.add(snippet)
    await db_session.flush()
    await db_session.refresh(snippet)

    assert snippet.visibility is Visibility.PRIVATE
    assert snippet.views == 0
    assert snippet.created_at.tzinfo is not None
    assert snippet.updated_at >= snippet.created_at


# ------------------------------------------------------------------ constraints


def _with_snippet(**overrides: object) -> Callable[[], list[Base]]:
    def build() -> list[Base]:
        return [make_snippet(make_user(), **overrides)]

    return build


def _expired_share_link() -> list[Base]:
    snippet = make_snippet(make_user())
    now = datetime.now(UTC)
    link = ShareLink(token_hash="a" * 64, expires_at=now - timedelta(hours=1))
    link.created_at = now
    return [snippet, _attach(link, snippet)]


def _attach(link: ShareLink, snippet: Snippet) -> ShareLink:
    snippet.id = uuid.uuid4()
    link.snippet_id = snippet.id
    return link


@pytest.mark.parametrize(
    "build",
    [
        pytest.param(lambda: [make_user("Dev@Example.com")], id="email-not-lowercase"),
        pytest.param(_with_snippet(title=""), id="empty-title"),
        pytest.param(_with_snippet(code="x" * (CODE_MAX_BYTES + 1)), id="code-over-100kb"),
        pytest.param(_with_snippet(language="Python"), id="language-uppercase"),
        pytest.param(_with_snippet(language="py thon"), id="language-space"),
        pytest.param(_with_snippet(views=-1), id="negative-views"),
        pytest.param(lambda: [Tag(name="Has Spaces")], id="tag-format"),
        pytest.param(_expired_share_link, id="share-link-expires-before-creation"),
    ],
)
async def test_check_constraints_reject_invalid_rows(
    db_session: AsyncSession, build: Callable[[], list[Base]]
) -> None:
    db_session.add_all(build())

    with pytest.raises(IntegrityError):
        await db_session.flush()


async def test_code_limit_counts_bytes_not_characters(db_session: AsyncSession) -> None:
    # "é" is 2 bytes in UTF-8, so this is under the limit in characters but over it in bytes.
    db_session.add(make_snippet(make_user(), code="é" * (CODE_MAX_BYTES // 2 + 1)))

    with pytest.raises(IntegrityError):
        await db_session.flush()


async def test_email_is_unique(db_session: AsyncSession) -> None:
    db_session.add(make_user("same@example.com"))
    await db_session.flush()
    db_session.add(make_user("same@example.com"))

    with pytest.raises(IntegrityError):
        await db_session.flush()


@pytest.mark.parametrize("language", ["python", "c++", "c#", "objective-c", "f#", "node.js"])
async def test_language_format_accepts_real_names(db_session: AsyncSession, language: str) -> None:
    db_session.add(make_snippet(make_user(), language=language))
    await db_session.flush()


# ------------------------------------------------------------------ cascades


async def test_deleting_user_deletes_their_snippets_and_tag_links(
    db_session: AsyncSession,
) -> None:
    user = make_user()
    tag = Tag(name="algorithms")
    snippet = make_snippet(user)
    snippet.tags = [tag]
    db_session.add(snippet)
    await db_session.flush()

    await db_session.delete(user)
    await db_session.flush()

    assert await db_session.scalar(select(func.count()).select_from(Snippet)) == 0
    assert await db_session.scalar(select(func.count()).select_from(snippet_tags)) == 0
    # Tags are shared between snippets, so the tag itself survives.
    assert await db_session.scalar(select(Tag.id).where(Tag.name == "algorithms")) is not None


# ------------------------------------------------------------------ app wiring


@pytest.fixture
def app_with_real_sessions(db_settings: Settings) -> FastAPI:
    app = create_app(db_settings)

    @app.get("/test/user-count")
    async def user_count(session: AsyncSession = Depends(get_session)) -> dict[str, int]:  # noqa: B008  (FastAPI's dependency syntax)
        count = await session.scalar(select(func.count()).select_from(User))
        return {"users": count or 0}

    return app


async def test_request_gets_a_working_session(app_with_real_sessions: FastAPI) -> None:
    async with app_with_real_sessions.router.lifespan_context(app_with_real_sessions):
        transport = httpx.ASGITransport(app=app_with_real_sessions)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/test/user-count")

    assert response.status_code == 200
    assert response.json() == {"users": 0}
