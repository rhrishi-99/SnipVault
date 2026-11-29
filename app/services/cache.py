"""Two-tier cache for snippet content: in-process LRU (L1), then Redis (L2), then Postgres.

**Validated by version, so it never serves stale content.** Every view of a
snippet already runs ``UPDATE ... SET views = views + 1 ... RETURNING
updated_at`` (to count the view and check visibility). ``updated_at`` changes
on every edit and only on edits, so it is the content's version: a cached
entry is used only if its ``updated_at`` equals the one Postgres just returned.
That holds across processes too: when another replica edits a snippet, this
process's L1 copy simply stops matching. TTLs only bound memory use.

A cache hit turns a view from three queries (the UPDATE, the snippet, its
tags) into one (the UPDATE). View counts never come from the cache.

Writes also delete the entry from both tiers (``invalidate``), so edited
content doesn't linger until it expires.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from datetime import datetime

from redis.asyncio import Redis

from app.core.domain import Visibility
from app.core.metrics import CACHE_LOOKUPS
from app.core.redis import KEY_PREFIX, Unavailable, get_text, tolerate_redis_errors
from app.db.models import Snippet
from app.ds.lru import LRUCache


@dataclass(frozen=True, slots=True)
class SnippetContent:
    """Everything shown about a snippet except its view count."""

    id: uuid.UUID
    owner_id: uuid.UUID
    title: str
    description: str | None
    code: str
    language: str
    tags: tuple[str, ...]
    visibility: Visibility
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_model(cls, snippet: Snippet) -> SnippetContent:
        """Build from a snippet whose ``tags`` are loaded."""
        return cls(
            id=snippet.id,
            owner_id=snippet.owner_id,
            title=snippet.title,
            description=snippet.description,
            code=snippet.code,
            language=snippet.language,
            tags=tuple(sorted(tag.name for tag in snippet.tags)),
            visibility=snippet.visibility,
            created_at=snippet.created_at,
            updated_at=snippet.updated_at,
        )

    def to_json(self) -> str:
        return json.dumps(
            {
                "id": str(self.id),
                "owner_id": str(self.owner_id),
                "title": self.title,
                "description": self.description,
                "code": self.code,
                "language": self.language,
                "tags": list(self.tags),
                "visibility": self.visibility.value,
                "created_at": self.created_at.isoformat(),
                "updated_at": self.updated_at.isoformat(),
            }
        )

    @classmethod
    def from_json(cls, raw: str) -> SnippetContent:
        data = json.loads(raw)
        return cls(
            id=uuid.UUID(data["id"]),
            owner_id=uuid.UUID(data["owner_id"]),
            title=data["title"],
            description=data["description"],
            code=data["code"],
            language=data["language"],
            tags=tuple(data["tags"]),
            visibility=Visibility(data["visibility"]),
            created_at=datetime.fromisoformat(data["created_at"]),
            updated_at=datetime.fromisoformat(data["updated_at"]),
        )


def _key(snippet_id: uuid.UUID) -> str:
    return f"{KEY_PREFIX}snippet:{snippet_id}"


class SnippetCache:
    """L1 (this process) + L2 (Redis, shared) cache of ``SnippetContent``.

    Args:
        redis: Shared Redis client.
        l1: This process's LRU cache.
        l2_ttl_seconds: How long Redis keeps an entry.
    """

    def __init__(
        self,
        redis: Redis,
        l1: LRUCache[uuid.UUID, SnippetContent],
        *,
        l2_ttl_seconds: int,
    ) -> None:
        self.redis = redis
        self._l1 = l1
        self._l2_ttl = l2_ttl_seconds

    async def get(self, snippet_id: uuid.UUID, version: datetime) -> SnippetContent | None:
        """Cached content of ``snippet_id``, if it's at ``version`` (its current ``updated_at``).

        Checks L1, then L2; an L2 hit is copied into L1. Entries at an older
        version are discarded. Redis errors count as a miss.
        """
        now = time.monotonic()
        local = self._l1.get(snippet_id, now)
        if local is not None and local.updated_at == version:
            CACHE_LOOKUPS.labels("l1", "hit").inc()
            return local
        if local is not None:
            self._l1.pop(snippet_id)
        CACHE_LOOKUPS.labels("l1", "stale" if local is not None else "miss").inc()

        raw = await get_text(self.redis, _key(snippet_id))
        if isinstance(raw, Unavailable):
            CACHE_LOOKUPS.labels("l2", "error").inc()
            return None
        if raw is None:
            CACHE_LOOKUPS.labels("l2", "miss").inc()
            return None
        shared = SnippetContent.from_json(raw)
        if shared.updated_at != version:
            CACHE_LOOKUPS.labels("l2", "stale").inc()
            return None
        CACHE_LOOKUPS.labels("l2", "hit").inc()
        self._l1.put(snippet_id, shared, now)
        return shared

    async def put(self, content: SnippetContent) -> None:
        """Store ``content`` in both tiers."""
        self._l1.put(content.id, content, time.monotonic())
        await tolerate_redis_errors(
            "set", self.redis.set(_key(content.id), content.to_json(), ex=self._l2_ttl), None
        )

    async def invalidate(self, snippet_id: uuid.UUID) -> None:
        """Drop ``snippet_id`` from both tiers (after an edit or delete).

        Only this process's L1 is cleared; other processes' copies stop
        matching the new version and are discarded on their next lookup.
        """
        self._l1.pop(snippet_id)
        await tolerate_redis_errors("delete", self.redis.delete(_key(snippet_id)), None)


_ERROR = "\x00redis-error"
