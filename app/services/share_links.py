"""Expiring share links: read access to one snippet, private ones included, for anyone with the URL.

The token is 256 bits from ``secrets`` (unguessable). Only its SHA-256 is
stored, so a leaked database (or backup, or log of a query) doesn't leak
working links; the raw token is returned once, when the link is created.
A plain hash suffices (no salt, no slow hash like argon2): the token is
random and long, so there's nothing to brute-force, unlike a password.

Expired and revoked links answer exactly like unknown ones (404). Celery Beat
deletes them hourly (``app/services/maintenance.py``).
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.db.models import ShareLink
from app.services.cache import SnippetCache
from app.services.snippets import SnippetView, count_view, owned_snippet

log = structlog.get_logger(__name__)

LINK_NOT_FOUND = "Share link not found"


@dataclass(frozen=True, slots=True)
class CreatedLink:
    link: ShareLink
    token: str
    """The raw token. Shown once; only its hash is stored."""


def hash_token(token: str) -> str:
    """SHA-256 hex digest of a share token, as stored in ``share_links.token_hash``."""
    return hashlib.sha256(token.encode()).hexdigest()


async def create_share_link(
    session: AsyncSession, snippet_id: uuid.UUID, user_id: uuid.UUID, *, ttl: timedelta
) -> CreatedLink:
    """Create a link to a snippet the caller owns, valid for ``ttl``.

    Raises:
        NotFoundError: If the snippet isn't visible to the caller.
        PermissionDeniedError: If it's visible (public) but not theirs.
    """
    await owned_snippet(session, snippet_id, user_id)
    token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    link = ShareLink(
        snippet_id=snippet_id, token_hash=hash_token(token), created_at=now, expires_at=now + ttl
    )
    session.add(link)
    await session.commit()
    log.info("share_link_created", share_link_id=str(link.id), snippet_id=str(snippet_id))
    return CreatedLink(link=link, token=token)


async def list_share_links(
    session: AsyncSession, snippet_id: uuid.UUID, user_id: uuid.UUID
) -> list[ShareLink]:
    """The owner's links to a snippet, newest first (tokens can't be shown again).

    Raises:
        NotFoundError: If the snippet isn't visible to the caller.
        PermissionDeniedError: If it's visible (public) but not theirs.
    """
    await owned_snippet(session, snippet_id, user_id)
    links = await session.scalars(
        select(ShareLink)
        .where(ShareLink.snippet_id == snippet_id)
        .order_by(ShareLink.created_at.desc(), ShareLink.id.desc())
    )
    return list(links)


async def revoke_share_link(
    session: AsyncSession, snippet_id: uuid.UUID, link_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    """Revoke one link to a snippet the caller owns. Revoking twice is a no-op.

    Raises:
        NotFoundError: If the snippet or link doesn't exist for the caller.
        PermissionDeniedError: If the snippet is public but not theirs.
    """
    await owned_snippet(session, snippet_id, user_id)
    exists = await session.scalar(
        select(ShareLink.id).where(ShareLink.id == link_id, ShareLink.snippet_id == snippet_id)
    )
    if exists is None:
        raise NotFoundError(LINK_NOT_FOUND)
    await session.execute(
        update(ShareLink)
        .where(ShareLink.id == link_id, ShareLink.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )
    await session.commit()


async def view_shared_snippet(
    session: AsyncSession, cache: SnippetCache, token: str
) -> SnippetView:
    """Resolve a share token and show its snippet, counting a view.

    Raises:
        NotFoundError: If the token is unknown, expired, or revoked (all alike).
    """
    snippet_id = await session.scalar(
        select(ShareLink.snippet_id).where(
            ShareLink.token_hash == hash_token(token),  # served by uq_share_links_token_hash
            ShareLink.revoked_at.is_(None),
            ShareLink.expires_at > datetime.now(UTC),
        )
    )
    view = await count_view(session, cache, snippet_id) if snippet_id is not None else None
    if view is None:
        raise NotFoundError(LINK_NOT_FOUND)
    return view
