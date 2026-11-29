"""Snippets: create, read (with view counting), list, update, delete.

Who may see what:
- A private snippet is visible only to its owner. For anyone else it doesn't
  exist (404), so its existence isn't revealed.
- A public snippet is visible to everyone, including anonymous callers, but
  only its owner may change or delete it (403 for anyone else).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TypedDict

import structlog
from sqlalchemy import ColumnElement, Select, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.domain import Visibility
from app.core.errors import NotFoundError, PermissionDeniedError
from app.db.models import Snippet, Tag, snippet_tags
from app.services.cache import SnippetCache, SnippetContent
from app.services.pagination import Page, build_page, newest_first_page
from app.services.search import bump_search_version

log = structlog.get_logger(__name__)

NOT_FOUND = "Snippet not found"


@dataclass(frozen=True, slots=True)
class NewSnippet:
    """A validated snippet to create. Tags are already normalized and unique."""

    title: str
    code: str
    language: str
    description: str | None = None
    visibility: Visibility = Visibility.PRIVATE
    tags: Sequence[str] = field(default_factory=tuple)


class SnippetChanges(TypedDict, total=False):
    """Fields to change; a missing key means "leave as is"."""

    title: str
    description: str | None
    code: str
    language: str
    visibility: Visibility
    tags: Sequence[str]


def _with_tags() -> Select[Snippet]:
    return select(Snippet).options(selectinload(Snippet.tags))


@dataclass(frozen=True, slots=True)
class SnippetView:
    """A snippet as shown to one viewer: its content plus the current view count."""

    content: SnippetContent
    views: int


async def create_snippet(
    session: AsyncSession, cache: SnippetCache, owner_id: uuid.UUID, new: NewSnippet
) -> Snippet:
    """Store a new snippet owned by ``owner_id``.

    Returns:
        The snippet, with tags loaded and server-set fields populated.
    """
    snippet = Snippet(
        owner_id=owner_id,
        title=new.title,
        description=new.description,
        code=new.code,
        language=new.language,
        visibility=new.visibility,
        tags=await _resolve_tags(session, new.tags),
    )
    session.add(snippet)
    await session.commit()
    log.info("snippet_created", snippet_id=str(snippet.id))
    if new.visibility is Visibility.PUBLIC:
        await bump_search_version(cache.redis)
    return await _reload(session, snippet.id)


async def view_snippet(
    session: AsyncSession,
    cache: SnippetCache,
    snippet_id: uuid.UUID,
    viewer_id: uuid.UUID | None,
) -> SnippetView:
    """Fetch a snippet for display and count the view.

    The permission check and the increment are one statement
    (``UPDATE ... SET views = views + 1 WHERE id = ? AND <visible> RETURNING``),
    so concurrent views are never lost and nothing is counted for a caller who
    can't see the snippet. The statement also returns ``updated_at``, which is
    the version the cache must match; on a cache miss, the content is loaded
    from Postgres and cached.

    Args:
        session: Database session; committed.
        cache: Snippet content cache.
        snippet_id: Snippet to view.
        viewer_id: The caller, or None if anonymous.

    Raises:
        NotFoundError: If the snippet doesn't exist or isn't visible to the caller.
    """
    visible = Snippet.visibility == Visibility.PUBLIC
    if viewer_id is not None:
        visible = or_(visible, Snippet.owner_id == viewer_id)
    view = await count_view(session, cache, snippet_id, visible)
    if view is None:
        raise NotFoundError(NOT_FOUND)
    return view


async def count_view(
    session: AsyncSession,
    cache: SnippetCache,
    snippet_id: uuid.UUID,
    allowed: ColumnElement[bool] | None = None,
) -> SnippetView | None:
    """Count one view of ``snippet_id`` and return it, if ``allowed`` holds.

    One statement (``UPDATE ... SET views = views + 1 WHERE id = ? AND <allowed>
    RETURNING views, updated_at``) checks access and counts the view
    atomically. ``updated_at`` is the content version the cache must match; on
    a miss, the content is loaded from Postgres and cached.

    Args:
        allowed: Extra access condition; None when access was already
            established (e.g. by a valid share link).

    Returns:
        The view, or None if the snippet doesn't exist or ``allowed`` is false.
    """
    statement = update(Snippet).where(Snippet.id == snippet_id)
    if allowed is not None:
        statement = statement.where(allowed)
    counted = (
        await session.execute(
            statement.values(views=Snippet.views + 1).returning(Snippet.views, Snippet.updated_at)
        )
    ).one_or_none()
    if counted is None:
        return None
    await session.commit()
    views, version = counted

    content = await cache.get(snippet_id, version)
    if content is None:
        content = SnippetContent.from_model(await _reload(session, snippet_id))
        await cache.put(content)
    return SnippetView(content=content, views=views)


async def list_own_snippets(
    session: AsyncSession,
    owner_id: uuid.UUID,
    *,
    tag: str | None,
    language: str | None,
    cursor: str | None,
    limit: int,
) -> Page[Snippet]:
    """The owner's snippets, newest first, optionally filtered by one tag and/or a language.

    Served by ``ix_snippets_owner_id_created_at_id`` (or the ``..._language_...``
    index when filtering by language) and, for tags, ``ix_snippet_tags_tag_id_snippet_id``.

    Raises:
        BadRequestError: If ``cursor`` is malformed.
    """
    statement = _with_tags().where(Snippet.owner_id == owner_id)
    if language is not None:
        statement = statement.where(Snippet.language == language)
    if tag is not None:
        statement = statement.where(
            Snippet.id.in_(
                select(snippet_tags.c.snippet_id)
                .join(Tag, Tag.id == snippet_tags.c.tag_id)
                .where(Tag.name == tag)
            )
        )
    rows = await session.scalars(newest_first_page(statement, cursor, limit))
    return build_page(list(rows), limit)


async def list_public_snippets(
    session: AsyncSession, *, cursor: str | None, limit: int
) -> Page[Snippet]:
    """All public snippets, newest first.

    Served by the partial index ``ix_snippets_public_created_at_id``.

    Raises:
        BadRequestError: If ``cursor`` is malformed.
    """
    statement = _with_tags().where(Snippet.visibility == Visibility.PUBLIC)
    rows = await session.scalars(newest_first_page(statement, cursor, limit))
    return build_page(list(rows), limit)


async def update_snippet(
    session: AsyncSession,
    cache: SnippetCache,
    snippet_id: uuid.UUID,
    user_id: uuid.UUID,
    changes: SnippetChanges,
) -> Snippet:
    """Apply ``changes`` to a snippet the caller owns. ``tags``, if given, replaces the set.

    Raises:
        NotFoundError: If the snippet isn't visible to the caller.
        PermissionDeniedError: If it's visible (public) but not theirs.
    """
    snippet = await owned_snippet(session, snippet_id, user_id)
    was_public = snippet.visibility is Visibility.PUBLIC
    if "title" in changes:
        snippet.title = changes["title"]
    if "description" in changes:
        snippet.description = changes["description"]
    if "code" in changes:
        snippet.code = changes["code"]
    if "language" in changes:
        snippet.language = changes["language"]
    if "visibility" in changes:
        snippet.visibility = changes["visibility"]
    if "tags" in changes:
        snippet.tags = await _resolve_tags(session, changes["tags"])
    # The only place updated_at changes, so it's a reliable content version
    # (the snippet cache depends on that). Set even when only tags changed.
    snippet.updated_at = func.clock_timestamp()  # SQL expression, evaluated on flush
    await session.commit()
    await cache.invalidate(snippet_id)
    if was_public or snippet.visibility is Visibility.PUBLIC:
        await bump_search_version(cache.redis)
    return await _reload(session, snippet_id)


async def delete_snippet(
    session: AsyncSession, cache: SnippetCache, snippet_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    """Delete a snippet the caller owns, with its tag links and share links (ON DELETE CASCADE).

    Raises:
        NotFoundError: If the snippet isn't visible to the caller.
        PermissionDeniedError: If it's visible (public) but not theirs.
    """
    snippet = await owned_snippet(session, snippet_id, user_id)
    was_public = snippet.visibility is Visibility.PUBLIC
    await session.execute(delete(Snippet).where(Snippet.id == snippet_id))
    await session.commit()
    await cache.invalidate(snippet_id)
    if was_public:
        await bump_search_version(cache.redis)
    log.info("snippet_deleted", snippet_id=str(snippet_id))


async def owned_snippet(
    session: AsyncSession, snippet_id: uuid.UUID, user_id: uuid.UUID
) -> Snippet:
    """Load a snippet the caller may change: it must be theirs.

    Raises:
        NotFoundError: If it doesn't exist or is someone else's private snippet.
        PermissionDeniedError: If it's someone else's public snippet.
    """
    snippet = await session.scalar(_with_tags().where(Snippet.id == snippet_id))
    if snippet is None or (
        snippet.owner_id != user_id and snippet.visibility is not Visibility.PUBLIC
    ):
        raise NotFoundError(NOT_FOUND)
    if snippet.owner_id != user_id:
        raise PermissionDeniedError("Only the owner can change this snippet")
    return snippet


async def _reload(session: AsyncSession, snippet_id: uuid.UUID) -> Snippet:
    # populate_existing: refresh an object already in the session (e.g. new views,
    # server-set updated_at) instead of returning its stale in-memory state.
    snippet = await session.scalar(
        _with_tags().where(Snippet.id == snippet_id).execution_options(populate_existing=True)
    )
    if snippet is None:  # pragma: no cover  (deleted between our own statements)
        raise NotFoundError(NOT_FOUND)
    return snippet


async def _resolve_tags(session: AsyncSession, names: Sequence[str]) -> list[Tag]:
    """Return Tag rows for ``names``, creating missing ones.

    ``INSERT ... ON CONFLICT DO NOTHING`` makes this safe when two requests
    introduce the same new tag at once: neither fails, both get the same row.
    """
    if not names:
        return []
    await session.execute(
        insert(Tag)
        .values([{"name": name} for name in names])
        .on_conflict_do_nothing(index_elements=[Tag.name])
    )
    tags = {tag.name: tag for tag in await session.scalars(select(Tag).where(Tag.name.in_(names)))}
    return [tags[name] for name in names]
