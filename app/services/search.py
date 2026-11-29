"""Autocomplete over public snippet titles and tags, served from in-memory tries.

Each API process holds its own index (two ``Trie``s), built from Postgres.
Keeping it fresh across processes uses a counter in Redis:

- Any write that adds, changes, or removes a public snippet increments
  ``snipvault:search:version`` (``bump_search_version``).
- Before answering, a process checks the counter, at most once every
  ``check_interval`` seconds, and rebuilds if it moved.
- If Redis is unreachable, the process rebuilds every ``fallback_interval``
  seconds instead, so results are at most that stale.

A rebuild reads every distinct public title and tag: O(public snippets). That's
fine for this project's scale; at millions of snippets the index would move to
a dedicated search service.

Matching is by prefix of the whole lowercased title or tag ("bin" finds
"Binary search"; "sea" doesn't).
"""

from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass
from typing import Literal

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.domain import Visibility
from app.core.metrics import SEARCH_INDEX_REBUILD_DURATION, SEARCH_INDEX_REBUILDS
from app.core.redis import KEY_PREFIX, Unavailable, get_text, tolerate_redis_errors
from app.db.models import Snippet, Tag, snippet_tags
from app.ds.trie import Trie

VERSION_KEY = f"{KEY_PREFIX}search:version"


@dataclass(frozen=True, slots=True)
class Suggestion:
    text: str
    kind: Literal["tag", "title"]


async def bump_search_version(redis: Redis) -> None:
    """Signal every process that public snippets changed. Best effort: a failure is logged."""
    await tolerate_redis_errors("incr", redis.incr(VERSION_KEY), None)


class SearchIndex:
    """One process's autocomplete index.

    Args:
        check_interval: Minimum seconds between Redis version checks (0 = every request).
        fallback_interval: Rebuild at least this often while Redis is unreachable.
    """

    def __init__(self, *, check_interval: float, fallback_interval: float) -> None:
        self._check_interval = check_interval
        self._fallback_interval = fallback_interval
        self._titles: Trie[str] = Trie()
        self._tags: Trie[str] = Trie()
        self._built = False
        self._version: str | None = None
        self._built_at = -math.inf
        self._checked_at = -math.inf
        # One rebuild at a time per process: concurrent requests that find the
        # index stale wait for the same rebuild instead of each running one.
        self._lock = asyncio.Lock()

    async def suggest(
        self, session: AsyncSession, redis: Redis, prefix: str, limit: int
    ) -> list[Suggestion]:
        """Tags and titles starting with ``prefix`` (case-insensitive), alphabetical.

        Args:
            session: Used only if the index must be rebuilt.
            redis: Used to check whether the index is current.
            prefix: What the user has typed so far.
            limit: Maximum suggestions.
        """
        await self._refresh_if_needed(session, redis)
        key = prefix.strip().lower()
        if not key:
            return []
        tags = [Suggestion(text, "tag") for _, text in self._tags.items_with_prefix(key, limit)]
        titles = [
            Suggestion(text, "title") for _, text in self._titles.items_with_prefix(key, limit)
        ]
        return sorted(tags + titles, key=lambda s: (s.text.lower(), s.kind))[:limit]

    async def _refresh_if_needed(self, session: AsyncSession, redis: Redis) -> None:
        if self._built and time.monotonic() - self._checked_at < self._check_interval:
            return
        async with self._lock:
            now = time.monotonic()
            if self._built and now - self._checked_at < self._check_interval:
                return  # another request refreshed while we waited for the lock
            self._checked_at = now
            version = await self._current_version(redis)
            if version is None:  # Redis unreachable: fall back to rebuilding on a timer
                stale = not self._built or now - self._built_at >= self._fallback_interval
            else:
                stale = not self._built or version != self._version
            if stale:
                await self._rebuild(session)
                self._version = version
                self._built_at = now

    async def _current_version(self, redis: Redis) -> str | None:
        value = await get_text(redis, VERSION_KEY)
        if isinstance(value, Unavailable):
            return None
        return value or "0"  # never bumped yet

    async def _rebuild(self, session: AsyncSession) -> None:
        start = time.perf_counter()
        public = Snippet.visibility == Visibility.PUBLIC
        titles: Trie[str] = Trie()
        for title in await session.scalars(select(Snippet.title).where(public).distinct()):
            titles.setdefault(title.lower(), title)
        tags: Trie[str] = Trie()
        tag_names = await session.scalars(
            select(Tag.name)
            .join(snippet_tags, snippet_tags.c.tag_id == Tag.id)
            .join(Snippet, Snippet.id == snippet_tags.c.snippet_id)
            .where(public)
            .distinct()
        )
        for name in tag_names:
            tags[name] = name
        # Swap in complete tries; a concurrent reader never sees a half-built index.
        self._titles, self._tags, self._built = titles, tags, True
        SEARCH_INDEX_REBUILDS.inc()
        SEARCH_INDEX_REBUILD_DURATION.observe(time.perf_counter() - start)


_ERROR = "\x00redis-error"
