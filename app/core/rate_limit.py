"""Rate limiting as a FastAPI dependency.

Usage on a route::

    @router.post("/login", dependencies=[Depends(rate_limit("login", capacity=5, per_seconds=60))])

allows bursts of 5 requests per client, refilling at 5 per minute. Clients are
identified by IP address. Each limiter lives on ``app.state`` (one per app,
created on first use), so separate app instances, such as one per test, never
share state.

Limits are per API process: with N replicas a client can make up to N times
the limit. See "Architecture decisions" in ``project_description.md``.
"""

from __future__ import annotations

import math
import time
from collections.abc import Awaitable, Callable

from fastapi import Request

from app.core.errors import RateLimitedError
from app.core.metrics import RATE_LIMIT_REJECTIONS
from app.ds.token_bucket import KeyedRateLimiter

UNKNOWN_CLIENT = "unknown"


def client_key(request: Request) -> str:
    """Identify the caller for rate limiting.

    Uses the client IP. uvicorn replaces it with the ``X-Forwarded-For`` value
    only for connections from ``--forwarded-allow-ips`` (default 127.0.0.1).
    Behind a reverse proxy, set that to the proxy's address; never to ``*`` on
    a directly exposed server, or clients could pick their own rate-limit key.
    """
    return request.client.host if request.client else UNKNOWN_CLIENT


def rate_limit(
    name: str, *, capacity: int, per_seconds: float
) -> Callable[[Request], Awaitable[None]]:
    """Build a dependency that allows ``capacity`` requests per ``per_seconds`` per client.

    Args:
        name: Identifies the limiter (and its metric label). Routes that share a
            name share a budget.
        capacity: Burst size, and requests allowed per window.
        per_seconds: Window length in seconds; the bucket refills at
            ``capacity / per_seconds`` tokens per second.

    Returns:
        An async dependency that raises ``RateLimitedError`` (429) when the
        client is over its limit.
    """

    async def enforce(request: Request) -> None:
        check_rate_limit(
            request, name, key=client_key(request), capacity=capacity, per_seconds=per_seconds
        )

    return enforce


def check_rate_limit(
    request: Request, name: str, *, key: str, capacity: int, per_seconds: float
) -> None:
    """Spend one token from ``key``'s bucket in limiter ``name``.

    The building block for both IP-keyed limits (``rate_limit``) and per-user
    limits (``app.api.deps.user_rate_limit``).

    Raises:
        RateLimitedError: If ``key`` is over the limit.
    """
    limiters: dict[str, KeyedRateLimiter] = request.app.state.rate_limiters
    limiter = limiters.get(name)
    if limiter is None:
        limiter = limiters.setdefault(name, KeyedRateLimiter(capacity, capacity / per_seconds))
    decision = limiter.try_acquire(key, time.monotonic())
    if not decision.allowed:
        RATE_LIMIT_REJECTIONS.labels(name).inc()
        raise RateLimitedError(retry_after_seconds=max(1, math.ceil(decision.retry_after)))
