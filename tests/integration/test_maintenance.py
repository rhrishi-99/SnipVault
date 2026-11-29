"""Purge jobs, against real Postgres."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import RefreshToken, ShareLink, Snippet, User
from app.services.maintenance import purge_refresh_tokens, purge_share_links

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)


async def snippet_owned_by_new_user(session: AsyncSession) -> tuple[User, Snippet]:
    user = User(email=f"{uuid.uuid4().hex[:8]}@example.com", password_hash="x")
    snippet = Snippet(owner=user, title="t", code="c", language="python")
    session.add(snippet)
    await session.flush()
    return user, snippet


def link(snippet: Snippet, *, expires: datetime, revoked: datetime | None = None) -> ShareLink:
    return ShareLink(
        snippet_id=snippet.id,
        token_hash=uuid.uuid4().hex * 2,
        created_at=expires - timedelta(hours=1),
        expires_at=expires,
        revoked_at=revoked,
    )


async def test_purges_expired_and_revoked_share_links_only(db_session: AsyncSession) -> None:
    _, snippet = await snippet_owned_by_new_user(db_session)
    live = link(snippet, expires=NOW + timedelta(hours=1))
    db_session.add_all(
        [
            link(snippet, expires=NOW - timedelta(seconds=1)),
            link(snippet, expires=NOW + timedelta(days=1), revoked=NOW - timedelta(minutes=5)),
            live,
        ]
    )
    await db_session.commit()

    deleted = await purge_share_links(db_session, now=NOW)

    assert deleted == 2
    assert list(await db_session.scalars(select(ShareLink.id))) == [live.id]
    assert await purge_share_links(db_session, now=NOW) == 0  # idempotent


async def test_purges_expired_refresh_tokens_but_keeps_revoked_live_ones(
    db_session: AsyncSession,
) -> None:
    user, _ = await snippet_owned_by_new_user(db_session)
    revoked_but_unexpired = RefreshToken(
        jti=uuid.uuid4(), user_id=user.id, expires_at=NOW + timedelta(days=1), revoked_at=NOW
    )
    db_session.add_all(
        [
            RefreshToken(jti=uuid.uuid4(), user_id=user.id, expires_at=NOW - timedelta(days=1)),
            revoked_but_unexpired,
        ]
    )
    await db_session.commit()

    deleted = await purge_refresh_tokens(db_session, now=NOW)

    # The revoked token must survive until it expires: reuse detection needs it.
    assert deleted == 1
    assert list(await db_session.scalars(select(RefreshToken.jti))) == [revoked_but_unexpired.jti]
