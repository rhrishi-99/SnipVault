"""Housekeeping run by Celery Beat: delete rows that can never be used again."""

from __future__ import annotations

from datetime import UTC, datetime

import structlog
from sqlalchemy import delete, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import RefreshToken, ShareLink

log = structlog.get_logger(__name__)


async def purge_share_links(session: AsyncSession, now: datetime | None = None) -> int:
    """Delete share links that have expired or been revoked.

    Served by ``ix_share_links_expires_at``. Idempotent: running it twice
    deletes nothing the second time.

    Returns:
        Number of links deleted.
    """
    now = now or datetime.now(UTC)
    result = await session.execute(
        delete(ShareLink).where(or_(ShareLink.expires_at <= now, ShareLink.revoked_at.is_not(None)))
    )
    await session.commit()
    deleted = int(result.rowcount)  # type: ignore[attr-defined]  # CursorResult of a DELETE has rowcount
    log.info("share_links_purged", deleted=deleted)
    return deleted


async def purge_refresh_tokens(session: AsyncSession, now: datetime | None = None) -> int:
    """Delete refresh tokens past their expiry.

    Revoked-but-unexpired tokens are kept on purpose: reuse detection needs to
    recognize them until they would have expired anyway. Served by
    ``ix_refresh_tokens_expires_at``.

    Returns:
        Number of tokens deleted.
    """
    now = now or datetime.now(UTC)
    result = await session.execute(delete(RefreshToken).where(RefreshToken.expires_at <= now))
    await session.commit()
    deleted = int(result.rowcount)  # type: ignore[attr-defined]  # CursorResult of a DELETE has rowcount
    log.info("refresh_tokens_purged", deleted=deleted)
    return deleted
