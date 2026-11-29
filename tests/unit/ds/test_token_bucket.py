from __future__ import annotations

import math

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.ds.token_bucket import Decision, KeyedRateLimiter, TokenBucket

capacities = st.floats(min_value=0.5, max_value=1_000, allow_nan=False, allow_infinity=False)
rates = st.floats(min_value=0.01, max_value=1_000, allow_nan=False, allow_infinity=False)
# Non-negative time steps between successive calls, in seconds.
steps = st.lists(st.floats(min_value=0, max_value=100, allow_nan=False), max_size=60)


# ------------------------------------------------------------------ TokenBucket: examples


def test_starts_full_and_allows_a_burst_up_to_capacity() -> None:
    bucket = TokenBucket(capacity=3, refill_rate=1, now=0)

    assert [bucket.try_consume(0) for _ in range(4)] == [True, True, True, False]


def test_refills_continuously_and_caps_at_capacity() -> None:
    bucket = TokenBucket(capacity=10, refill_rate=2, now=0)
    for _ in range(10):
        bucket.try_consume(0)

    assert bucket.available(now=1.5) == pytest.approx(3.0)
    assert bucket.available(now=1_000) == 10


def test_retry_after_is_exact_wait_for_missing_tokens() -> None:
    bucket = TokenBucket(capacity=5, refill_rate=0.5, now=0)
    for _ in range(5):
        bucket.try_consume(0)

    assert bucket.retry_after(now=0, cost=2) == pytest.approx(4.0)
    assert bucket.retry_after(now=10) == 0.0


def test_rejected_request_spends_nothing() -> None:
    bucket = TokenBucket(capacity=2, refill_rate=1, now=0)
    bucket.try_consume(0, cost=1.5)

    assert bucket.try_consume(0, cost=1) is False
    assert bucket.available(0) == pytest.approx(0.5)


def test_clock_going_backwards_neither_refunds_nor_breaks() -> None:
    bucket = TokenBucket(capacity=1, refill_rate=1, now=100)
    bucket.try_consume(100)

    assert bucket.try_consume(50) is False
    assert bucket.available(100.5) == pytest.approx(0.5)


def test_exposes_configuration() -> None:
    bucket = TokenBucket(capacity=4, refill_rate=0.25, now=0)

    assert (bucket.capacity, bucket.refill_rate) == (4.0, 0.25)


@pytest.mark.parametrize("bad", [0, -1, math.inf, math.nan])
@pytest.mark.parametrize("field", ["capacity", "refill_rate"])
def test_rejects_invalid_configuration(field: str, bad: float) -> None:
    kwargs = {"capacity": 1.0, "refill_rate": 1.0, field: bad}

    with pytest.raises(ValueError, match=field):
        TokenBucket(now=0, **kwargs)


@pytest.mark.parametrize("cost", [0, -1, 1.01, math.nan, math.inf])
def test_rejects_costs_that_could_never_succeed(cost: float) -> None:
    bucket = TokenBucket(capacity=1, refill_rate=1, now=0)

    with pytest.raises(ValueError, match="cost"):
        bucket.try_consume(0, cost=cost)
    with pytest.raises(ValueError, match="cost"):
        bucket.retry_after(0, cost=cost)


@pytest.mark.parametrize("now", [math.nan, math.inf, -math.inf])
def test_rejects_non_finite_time(now: float) -> None:
    bucket = TokenBucket(capacity=1, refill_rate=1, now=0)

    with pytest.raises(ValueError, match="now"):
        bucket.try_consume(now)


# ------------------------------------------------------------------ TokenBucket: properties


@given(capacity=capacities, rate=rates, gaps=steps)
def test_tokens_always_stay_between_zero_and_capacity(
    capacity: float, rate: float, gaps: list[float]
) -> None:
    bucket = TokenBucket(capacity, rate, now=0)
    now = 0.0
    for gap in gaps:
        now += gap
        bucket.try_consume(now, cost=min(1.0, capacity))
        assert 0.0 <= bucket.available(now) <= capacity


@given(capacity=capacities, rate=rates, gaps=steps)
def test_never_allows_more_than_burst_plus_refill(
    capacity: float, rate: float, gaps: list[float]
) -> None:
    # The defining guarantee: over any run of length T, at most
    # capacity + rate * T tokens can be spent.
    cost = min(1.0, capacity)
    bucket = TokenBucket(capacity, rate, now=0)
    now, spent, calls = 0.0, 0.0, 0
    for gap in gaps:
        now += gap
        for _ in range(3):  # several attempts per instant, to probe bursts
            calls += 1
            if bucket.try_consume(now, cost):
                spent += cost
    tolerance = 1e-6 * max(1.0, capacity + rate * now) + calls * 1e-9
    assert spent <= capacity + rate * now + tolerance


@given(
    capacity=st.floats(min_value=0.5, max_value=50),
    rate=rates,
    # Up to ~30 years of uptime: large clock values are where float rounding bites.
    start=st.floats(min_value=0, max_value=1e9),
)
def test_waiting_retry_after_always_succeeds(capacity: float, rate: float, start: float) -> None:
    cost = min(1.0, capacity)
    bucket = TokenBucket(capacity, rate, now=start)
    while bucket.try_consume(start, cost):
        pass

    wait = bucket.retry_after(start, cost)

    assert wait > 0
    assert bucket.try_consume(start + wait, cost)


# ------------------------------------------------------------------ KeyedRateLimiter


def test_keys_have_independent_buckets() -> None:
    limiter = KeyedRateLimiter(capacity=1, refill_rate=1)

    assert limiter.try_acquire("a", now=0).allowed
    assert limiter.try_acquire("b", now=0).allowed
    assert limiter.try_acquire("a", now=0) == Decision(allowed=False, retry_after=1.0)


def test_evicts_least_recently_used_key_when_full() -> None:
    limiter = KeyedRateLimiter(capacity=1, refill_rate=0.001, max_keys=2)
    limiter.try_acquire("a", now=0)
    limiter.try_acquire("b", now=0)
    limiter.try_acquire("a", now=0)  # touch "a": "b" is now least recently used

    limiter.try_acquire("c", now=0)  # evicts "b"

    assert len(limiter) == 2
    assert limiter.try_acquire("b", now=0).allowed  # forgotten, so full again
    assert not limiter.try_acquire("c", now=0).allowed  # "c" was kept


@given(keys=st.lists(st.integers(0, 50), max_size=100), max_keys=st.integers(1, 20))
def test_memory_never_exceeds_max_keys(keys: list[int], max_keys: int) -> None:
    limiter = KeyedRateLimiter(capacity=1, refill_rate=1, max_keys=max_keys)
    for key in keys:
        limiter.try_acquire(str(key), now=0)
        assert len(limiter) <= max_keys


@pytest.mark.parametrize(
    ("kwargs", "field"),
    [
        ({"capacity": 0, "refill_rate": 1}, "capacity"),
        ({"capacity": 1, "refill_rate": -1}, "refill_rate"),
        ({"capacity": 1, "refill_rate": 1, "max_keys": 0}, "max_keys"),
    ],
)
def test_limiter_rejects_invalid_configuration(kwargs: dict[str, float], field: str) -> None:
    with pytest.raises(ValueError, match=field):
        KeyedRateLimiter(**kwargs)  # type: ignore[arg-type]  # max_keys passed as float on purpose
