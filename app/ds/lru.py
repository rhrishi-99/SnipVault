"""A least-recently-used (LRU) cache with optional time-to-live.

Holds at most ``capacity`` entries. Reading or writing an entry makes it the
most recently used; when a new entry would exceed the capacity, the least
recently used one is evicted. With a ``ttl``, entries also expire that many
seconds after they were written.

Built from a hash map (key → node) plus a doubly linked list of nodes ordered
from least to most recently used. The map finds a node in O(1); the list moves
or removes it in O(1) by relinking neighbours. Sentinel head and tail nodes
mean no operation has to special-case an empty list or the ends.

As with ``token_bucket``, the caller passes the current time (``now``,
seconds on a monotonic clock), so the module does no I/O and is deterministic
under test. Expired entries are removed lazily, when looked up.

Example:
    >>> cache = LRUCache[str, int](capacity=2)
    >>> cache.put("a", 1, now=0); cache.put("b", 2, now=0)
    >>> cache.get("a", now=0)   # "a" is now the most recently used
    1
    >>> cache.put("c", 3, now=0)  # evicts "b", the least recently used
    >>> cache.get("b", now=0) is None
    True
    >>> list(cache)
    ['a', 'c']

Not thread-safe; asyncio code on one event loop needs no locking.
"""

from __future__ import annotations

import math
from collections.abc import Hashable, Iterator
from dataclasses import dataclass
from typing import overload


@dataclass(slots=True)
class CacheStats:
    """Counters since the cache was created (or last cleared)."""

    hits: int = 0
    misses: int = 0
    evictions: int = 0
    """Entries dropped to make room."""
    expirations: int = 0
    """Entries found expired on lookup."""


class _Node[K, V]:
    __slots__ = ("expires_at", "key", "next", "prev", "value")

    def __init__(self, key: K, value: V, expires_at: float) -> None:
        self.key = key
        self.value = value
        self.expires_at = expires_at
        self.prev: _Node[K, V] = self
        self.next: _Node[K, V] = self


class LRUCache[K: Hashable, V]:
    """Fixed-capacity cache that evicts the least recently used entry.

    Args:
        capacity: Maximum number of entries (at least 1).
        ttl: Seconds an entry stays valid after being written; None for no expiry.

    Raises:
        ValueError: If ``capacity`` < 1 or ``ttl`` isn't positive and finite.
    """

    __slots__ = ("_capacity", "_head", "_map", "_tail", "_ttl", "stats")

    def __init__(self, capacity: int, ttl: float | None = None) -> None:
        """Create an empty cache.

        Complexity:
            O(1) time, O(1) space.
        """
        if capacity < 1:
            raise ValueError(f"capacity must be at least 1, got {capacity!r}")
        if ttl is not None and not (math.isfinite(ttl) and ttl > 0):
            raise ValueError(f"ttl must be a positive, finite number or None, got {ttl!r}")
        self._capacity = capacity
        self._ttl = ttl
        self._map: dict[K, _Node[K, V]] = {}
        # Sentinels: head.next is the least recently used, tail.prev the most.
        # Their key/value are never read.
        self._head: _Node[K, V] = _Node(None, None, math.inf)  # type: ignore[arg-type]
        self._tail: _Node[K, V] = _Node(None, None, math.inf)  # type: ignore[arg-type]
        self._head.next = self._tail
        self._tail.prev = self._head
        self.stats = CacheStats()

    @property
    def capacity(self) -> int:
        """Maximum number of entries.

        Complexity:
            O(1) time, O(1) space.
        """
        return self._capacity

    def __len__(self) -> int:
        """Entries held, including expired ones not yet looked up (and so not yet removed).

        Complexity:
            O(1) time, O(1) space.
        """
        return len(self._map)

    def __iter__(self) -> Iterator[K]:
        """Keys from least to most recently used (expired ones included).

        Complexity:
            O(n) time to exhaust, O(1) space.
        """
        node = self._head.next
        while node is not self._tail:
            yield node.key
            node = node.next

    @overload
    def get(self, key: K, now: float) -> V | None: ...
    @overload
    def get[D](self, key: K, now: float, default: D) -> V | D: ...

    def get(self, key: K, now: float, default: object = None) -> object:
        """Value for ``key`` if present and unexpired, else ``default``.

        A hit makes ``key`` the most recently used. An expired entry is removed.

        Complexity:
            O(1) average time, O(1) space.
        """
        node = self._map.get(key)
        if node is None:
            self.stats.misses += 1
            return default
        if now >= node.expires_at:
            self._remove(node)
            self.stats.expirations += 1
            self.stats.misses += 1
            return default
        self._move_to_end(node)
        self.stats.hits += 1
        return node.value

    def put(self, key: K, value: V, now: float) -> None:
        """Store ``value`` under ``key`` as the most recently used entry.

        Overwriting resets the entry's expiry. Inserting a new key into a full
        cache evicts the least recently used entry first.

        Complexity:
            O(1) average time; O(1) space per entry.
        """
        expires_at = math.inf if self._ttl is None else now + self._ttl
        node = self._map.get(key)
        if node is not None:
            node.value = value
            node.expires_at = expires_at
            self._move_to_end(node)
            return
        if len(self._map) >= self._capacity:
            self._remove(self._head.next)
            self.stats.evictions += 1
        node = _Node(key, value, expires_at)
        self._map[key] = node
        self._link_before_tail(node)

    def pop(self, key: K) -> V | None:
        """Remove ``key`` (e.g. to invalidate it after a write) and return its value.

        Returns:
            The removed value, or None if ``key`` wasn't cached. Expiry is
            ignored: invalidation must work whether or not the entry is stale.

        Complexity:
            O(1) average time, O(1) space.
        """
        node = self._map.get(key)
        if node is None:
            return None
        self._remove(node)
        return node.value

    def clear(self) -> None:
        """Remove every entry and reset the statistics.

        Complexity:
            O(1) time (the old nodes are freed by the garbage collector), O(1) space.
        """
        self._map.clear()
        self._head.next = self._tail
        self._tail.prev = self._head
        self.stats = CacheStats()

    def _remove(self, node: _Node[K, V]) -> None:
        del self._map[node.key]
        self._unlink(node)

    def _move_to_end(self, node: _Node[K, V]) -> None:
        self._unlink(node)
        self._link_before_tail(node)

    def _unlink(self, node: _Node[K, V]) -> None:
        node.prev.next = node.next
        node.next.prev = node.prev

    def _link_before_tail(self, node: _Node[K, V]) -> None:
        last = self._tail.prev
        last.next = node
        node.prev = last
        node.next = self._tail
        self._tail.prev = node
