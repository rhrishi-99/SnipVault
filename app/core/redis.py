"""Redis client and a guard that turns Redis failures into graceful degradation.

Redis only ever holds derived data here (cache entries, a change counter), so
an outage must slow the app down, not break it. Every Redis call goes through
``tolerate_redis_errors``: on failure it logs a warning, counts it, and returns
a fallback, and the caller carries on with Postgres.
"""

from __future__ import annotations

import enum
from collections.abc import Awaitable

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import Settings
from app.core.metrics import REDIS_ERRORS

log = structlog.get_logger(__name__)


class Unavailable(enum.Enum):
    """Marks "Redis couldn't be reached", as distinct from "key not found" (None)."""

    UNAVAILABLE = "unavailable"


UNAVAILABLE = Unavailable.UNAVAILABLE


async def get_text(redis: Redis, key: str) -> str | Unavailable | None:
    """``GET key`` as text: the value, None if the key doesn't exist, or ``UNAVAILABLE``."""
    value = await tolerate_redis_errors("get", redis.get(key), fallback=UNAVAILABLE)
    if isinstance(value, bytes):  # only if a client was built without decode_responses
        return value.decode()
    return value


KEY_PREFIX = "snipvault:"


def build_redis(settings: Settings) -> Redis:
    """Create a client. It connects lazily, on the first command.

    Short timeouts make an unreachable Redis fail fast rather than stall requests.
    """
    return Redis.from_url(
        settings.redis_url.get_secret_value(),
        decode_responses=True,
        socket_timeout=settings.redis_timeout_seconds,
        socket_connect_timeout=settings.redis_timeout_seconds,
    )


async def tolerate_redis_errors[T](operation: str, call: Awaitable[T], fallback: T) -> T:
    """Await ``call``; if Redis fails, log and count it and return ``fallback``.

    Args:
        operation: Short name for logs and the ``snipvault_redis_errors_total`` label.
        call: The Redis command, already invoked (an awaitable).
        fallback: Value to use when Redis is unavailable.
    """
    try:
        return await call
    except (RedisError, OSError) as exc:
        REDIS_ERRORS.labels(operation).inc()
        log.warning("redis_unavailable", operation=operation, error=type(exc).__name__)
        return fallback
