"""Token bucket rate limiting.

A bucket holds up to ``capacity`` tokens and refills continuously at
``refill_rate`` tokens per second. Each request spends ``cost`` tokens and is
rejected if the bucket doesn't hold enough. This allows short bursts (up to
``capacity`` requests at once) while capping the long-run average at
``refill_rate`` requests per second.

The caller passes the current time (``now``, in seconds on any monotonic
clock) to every method. The module never reads a clock itself, so it does no
I/O and behaves deterministically under test.

Example:
    >>> bucket = TokenBucket(capacity=2, refill_rate=1.0, now=0.0)
    >>> bucket.try_consume(now=0.0), bucket.try_consume(now=0.0), bucket.try_consume(now=0.0)
    (True, True, False)
    >>> bucket.retry_after(now=0.0)
    1.0
    >>> bucket.try_consume(now=1.0)
    True
"""

from __future__ import annotations

import math
from collections import OrderedDict
from dataclasses import dataclass

# Absolute tolerance for float rounding in token arithmetic. See `_tolerance`.
_EPSILON = 1e-9


def _require_positive_finite(name: str, value: float) -> None:
    if not (math.isfinite(value) and value > 0):
        raise ValueError(f"{name} must be a positive, finite number, got {value!r}")


class TokenBucket:
    """A single token bucket.

    Args:
        capacity: Maximum tokens held; also the largest allowed burst.
        refill_rate: Tokens added per second.
        now: Current time in seconds. The bucket starts full.

    Raises:
        ValueError: If ``capacity`` or ``refill_rate`` isn't positive and finite.
    """

    __slots__ = ("_capacity", "_refill_rate", "_tokens", "_updated_at")

    def __init__(self, capacity: float, refill_rate: float, now: float) -> None:
        """Create a full bucket.

        Complexity:
            O(1) time, O(1) space.
        """
        _require_positive_finite("capacity", capacity)
        _require_positive_finite("refill_rate", refill_rate)
        self._capacity = float(capacity)
        self._refill_rate = float(refill_rate)
        self._tokens = float(capacity)
        self._updated_at = float(now)

    @property
    def capacity(self) -> float:
        """Maximum tokens the bucket holds.

        Complexity:
            O(1) time, O(1) space.
        """
        return self._capacity

    @property
    def refill_rate(self) -> float:
        """Tokens added per second.

        Complexity:
            O(1) time, O(1) space.
        """
        return self._refill_rate

    def available(self, now: float) -> float:
        """Tokens available at time ``now``.

        Complexity:
            O(1) time, O(1) space.
        """
        self._refill(now)
        return self._tokens

    def try_consume(self, now: float, cost: float = 1.0) -> bool:
        """Spend ``cost`` tokens if available.

        Args:
            now: Current time in seconds.
            cost: Tokens this request needs; must be in ``(0, capacity]``.

        Returns:
            True if the tokens were spent (request allowed), False otherwise.
            A rejected request spends nothing.

        Raises:
            ValueError: If ``cost`` is outside ``(0, capacity]``; such a request
                could never succeed.

        Complexity:
            O(1) time, O(1) space.
        """
        self._check_cost(cost)
        self._refill(now)
        if self._tokens + self._tolerance(now) >= cost:
            self._tokens = max(0.0, self._tokens - cost)
            return True
        return False

    def retry_after(self, now: float, cost: float = 1.0) -> float:
        """Seconds until ``cost`` tokens will be available; 0.0 if they already are.

        Raises:
            ValueError: If ``cost`` is outside ``(0, capacity]``.

        Complexity:
            O(1) time, O(1) space.
        """
        self._check_cost(cost)
        self._refill(now)
        missing = cost - self._tokens
        return 0.0 if missing <= self._tolerance(now) else missing / self._refill_rate

    def _tolerance(self, now: float) -> float:
        # Waiting exactly `retry_after` seconds must succeed. But `now + wait` is
        # rounded to the nearest representable float, which at large clock values
        # (a monotonic clock after days of uptime) can lose up to one ULP of `now`;
        # times the refill rate, that's the token error to forgive.
        return _EPSILON + 2 * self._refill_rate * math.ulp(now)

    def _refill(self, now: float) -> None:
        if not math.isfinite(now):
            raise ValueError(f"now must be finite, got {now!r}")
        elapsed = now - self._updated_at
        # If the clock didn't advance (or went backwards), change nothing: never
        # refund tokens, and never move the bucket's notion of time backwards.
        if elapsed > 0:
            self._tokens = min(self._capacity, self._tokens + elapsed * self._refill_rate)
            self._updated_at = now

    def _check_cost(self, cost: float) -> None:
        if not (math.isfinite(cost) and 0 < cost <= self._capacity):
            raise ValueError(f"cost must be in (0, {self._capacity}], got {cost!r}")


@dataclass(frozen=True, slots=True)
class Decision:
    """Outcome of a rate-limit check."""

    allowed: bool
    retry_after: float
    """Seconds to wait before retrying; 0.0 when allowed."""


class KeyedRateLimiter:
    """One token bucket per key (for example, per client IP), in bounded memory.

    At most ``max_keys`` buckets are kept. When a new key would exceed that,
    the least recently used bucket is dropped. A dropped client simply starts
    again with a full bucket, so eviction errs on the side of allowing requests,
    and memory can't grow without limit under a flood of distinct keys.

    Args:
        capacity: Burst size for every key.
        refill_rate: Tokens per second for every key.
        max_keys: Maximum number of buckets kept at once.

    Raises:
        ValueError: If any argument is out of range.
    """

    __slots__ = ("_buckets", "_capacity", "_max_keys", "_refill_rate")

    def __init__(self, capacity: float, refill_rate: float, max_keys: int = 10_000) -> None:
        """Create an empty limiter.

        Complexity:
            O(1) time, O(1) space.
        """
        _require_positive_finite("capacity", capacity)
        _require_positive_finite("refill_rate", refill_rate)
        if max_keys < 1:
            raise ValueError(f"max_keys must be at least 1, got {max_keys!r}")
        self._capacity = capacity
        self._refill_rate = refill_rate
        self._max_keys = max_keys
        self._buckets: OrderedDict[str, TokenBucket] = OrderedDict()

    def __len__(self) -> int:
        """Number of keys currently tracked.

        Complexity:
            O(1) time, O(1) space.
        """
        return len(self._buckets)

    def try_acquire(self, key: str, now: float, cost: float = 1.0) -> Decision:
        """Spend ``cost`` tokens from ``key``'s bucket if available.

        Args:
            key: Identifies the client being limited.
            now: Current time in seconds.
            cost: Tokens this request needs; must be in ``(0, capacity]``.

        Returns:
            Whether the request is allowed and, if not, how long to wait.

        Raises:
            ValueError: If ``cost`` is outside ``(0, capacity]``.

        Complexity:
            O(1) amortized time; O(max_keys) space overall.
        """
        bucket = self._buckets.get(key)
        if bucket is None:
            bucket = TokenBucket(self._capacity, self._refill_rate, now)
            self._buckets[key] = bucket
            if len(self._buckets) > self._max_keys:
                self._buckets.popitem(last=False)
        else:
            self._buckets.move_to_end(key)

        if bucket.try_consume(now, cost):
            return Decision(allowed=True, retry_after=0.0)
        return Decision(allowed=False, retry_after=bucket.retry_after(now, cost))
