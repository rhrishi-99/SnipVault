from __future__ import annotations

import math

import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule

from app.ds.lru import CacheStats, LRUCache

# ------------------------------------------------------------------ examples


def test_evicts_least_recently_used() -> None:
    cache = LRUCache[str, int](capacity=2)
    cache.put("a", 1, now=0)
    cache.put("b", 2, now=0)
    cache.get("a", now=0)  # "b" is now least recently used

    cache.put("c", 3, now=0)

    assert list(cache) == ["a", "c"]
    assert cache.get("b", now=0) is None
    assert cache.stats.evictions == 1


def test_overwrite_refreshes_recency_without_evicting() -> None:
    cache = LRUCache[str, int](capacity=2)
    cache.put("a", 1, now=0)
    cache.put("b", 2, now=0)

    cache.put("a", 10, now=0)
    cache.put("c", 3, now=0)  # evicts "b", not "a"

    assert list(cache) == ["a", "c"]
    assert cache.get("a", now=0) == 10
    assert len(cache) == 2


def test_entries_expire_after_ttl() -> None:
    cache = LRUCache[str, int](capacity=10, ttl=5)
    cache.put("a", 1, now=100)

    assert cache.get("a", now=104.9) == 1
    assert cache.get("a", now=105) is None  # expiry is inclusive of the deadline
    assert "a" not in list(cache)  # removed on lookup
    assert cache.stats == CacheStats(hits=1, misses=1, expirations=1)


def test_overwrite_resets_expiry() -> None:
    cache = LRUCache[str, int](capacity=10, ttl=5)
    cache.put("a", 1, now=0)

    cache.put("a", 2, now=4)

    assert cache.get("a", now=8) == 2


def test_without_ttl_entries_never_expire() -> None:
    cache = LRUCache[str, int](capacity=1)
    cache.put("a", 1, now=0)

    assert cache.get("a", now=1e12) == 1


def test_get_returns_default_on_miss() -> None:
    cache = LRUCache[str, int](capacity=1)

    assert cache.get("missing", now=0, default=-1) == -1
    assert cache.stats.misses == 1


def test_none_values_are_distinguishable_with_a_sentinel_default() -> None:
    cache = LRUCache[str, None](capacity=1)
    cache.put("k", None, now=0)
    missing = object()

    assert cache.get("k", now=0, default=missing) is None
    assert cache.get("other", now=0, default=missing) is missing


def test_pop_invalidates_even_expired_entries() -> None:
    cache = LRUCache[str, int](capacity=2, ttl=1)
    cache.put("a", 1, now=0)

    assert cache.pop("a") == 1  # stale, but still removed and returned
    assert cache.pop("a") is None
    assert len(cache) == 0


def test_clear_empties_cache_and_resets_stats() -> None:
    cache = LRUCache[str, int](capacity=2)
    cache.put("a", 1, now=0)
    cache.get("a", now=0)

    cache.clear()

    assert len(cache) == 0
    assert list(cache) == []
    assert cache.stats == CacheStats()
    cache.put("b", 2, now=0)
    assert list(cache) == ["b"]


def test_capacity_one_keeps_only_the_latest() -> None:
    cache = LRUCache[int, int](capacity=1)
    for i in range(5):
        cache.put(i, i, now=0)

    assert list(cache) == [4]
    assert cache.capacity == 1
    assert cache.stats.evictions == 4


@pytest.mark.parametrize(
    ("kwargs", "field"),
    [
        ({"capacity": 0}, "capacity"),
        ({"capacity": 1, "ttl": 0}, "ttl"),
        ({"capacity": 1, "ttl": -1}, "ttl"),
        ({"capacity": 1, "ttl": math.inf}, "ttl"),
        ({"capacity": 1, "ttl": math.nan}, "ttl"),
    ],
)
def test_rejects_invalid_configuration(kwargs: dict[str, float], field: str) -> None:
    with pytest.raises(ValueError, match=field):
        LRUCache[str, int](**kwargs)  # type: ignore[arg-type]  # capacity passed as float on purpose


# ------------------------------------------------------------------ stateful property test


class LRUAgainstModel(RuleBasedStateMachine):
    """Random operations on the cache and on an obviously-correct model.

    The model is a list of (key, value, expires_at) from least to most recently
    used: O(n) per operation, but simple enough to be right by inspection.
    """

    # Short TTLs and small time steps make "exactly at the expiry instant" common.
    @initialize(capacity=st.integers(1, 5), ttl=st.one_of(st.none(), st.integers(1, 3)))
    def setup(self, capacity: int, ttl: int | None) -> None:
        self.capacity = capacity
        self.ttl = ttl
        self.cache = LRUCache[int, int](capacity, ttl)
        self.model: list[tuple[int, int, float]] = []
        self.now = 0.0

    def _model_find(self, key: int) -> int | None:
        return next((i for i, (k, _, _) in enumerate(self.model) if k == key), None)

    @precondition(lambda self: hasattr(self, "cache"))
    @rule(seconds=st.integers(0, 2))
    def advance_time(self, seconds: int) -> None:
        self.now += seconds

    @precondition(lambda self: hasattr(self, "cache"))
    @rule(key=st.integers(0, 7), value=st.integers())
    def put(self, key: int, value: int) -> None:
        self.cache.put(key, value, self.now)
        expires_at = math.inf if self.ttl is None else self.now + self.ttl
        index = self._model_find(key)
        if index is not None:
            del self.model[index]
        elif len(self.model) >= self.capacity:
            del self.model[0]
        self.model.append((key, value, expires_at))

    @precondition(lambda self: hasattr(self, "cache"))
    @rule(key=st.integers(0, 7))
    def get(self, key: int) -> None:
        index = self._model_find(key)
        expected: int | None = None
        if index is not None:
            k, value, expires_at = self.model.pop(index)
            if self.now < expires_at:
                expected = value
                self.model.append((k, value, expires_at))
        assert self.cache.get(key, self.now) == expected

    @precondition(
        lambda self: (
            hasattr(self, "cache")
            and any(math.isfinite(expires_at) for _, _, expires_at in self.model)
        )
    )
    @rule(data=st.data())
    def get_exactly_at_expiry(self, data: st.DataObject) -> None:
        # Random time steps rarely land on an expiry instant by chance; this rule
        # goes there on purpose, so off-by-one expiry bugs can't hide.
        expiring = [(k, e) for k, _, e in self.model if math.isfinite(e)]
        key, expires_at = data.draw(st.sampled_from(expiring))
        self.now = max(self.now, expires_at)
        self.get(key)

    @precondition(lambda self: hasattr(self, "cache"))
    @rule(key=st.integers(0, 7))
    def pop(self, key: int) -> None:
        index = self._model_find(key)
        expected = self.model.pop(index)[1] if index is not None else None
        assert self.cache.pop(key) == expected

    @invariant()
    def same_order_and_size(self) -> None:
        if hasattr(self, "cache"):
            assert list(self.cache) == [k for k, _, _ in self.model]
            assert len(self.cache) <= self.capacity

    @invariant()
    def links_are_consistent(self) -> None:
        # Walking backwards from the tail must visit the same nodes as walking forwards.
        if hasattr(self, "cache"):
            backwards, node = [], self.cache._tail.prev
            while node is not self.cache._head:
                backwards.append(node.key)
                node = node.prev
            assert backwards[::-1] == list(self.cache)


TestLRUAgainstModel = LRUAgainstModel.TestCase
TestLRUAgainstModel.settings = settings(max_examples=80, stateful_step_count=40, deadline=None)
