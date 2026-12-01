"""Application factory.

Run with ``uvicorn app.main:create_app --factory``. There is deliberately no
module-level ``app``: building one at import time would read settings and
fail wherever ``SNIPVAULT_DATABASE_URL`` isn't set, including tests.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from app import __version__
from app.api import metrics
from app.api.router import api_router
from app.core.celery import JobQueue, create_celery
from app.core.config import Settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.core.redis import build_redis
from app.core.security import PasswordHasher, Tokens
from app.db.session import build_engine, build_sessionmaker
from app.ds.lru import LRUCache
from app.services.cache import SnippetCache
from app.services.search import SearchIndex


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Runs around the server's lifetime: close connection pools on shutdown."""
    yield
    engine: AsyncEngine = app.state.engine
    await engine.dispose()
    redis: Redis = app.state.redis
    await redis.aclose()


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build a fully configured FastAPI application.

    Args:
        settings: Settings to use; read from the environment when omitted.
            Tests pass their own.

    Returns:
        The configured app, with its own engine and session factory on ``app.state``.
    """
    settings = settings or Settings()
    configure_logging(settings.log_level, json=settings.log_json)

    app = FastAPI(title="SnipVault", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = build_engine(settings)
    app.state.sessionmaker = build_sessionmaker(app.state.engine)
    app.state.rate_limiters = {}  # name -> KeyedRateLimiter, filled by app.core.rate_limit
    app.state.password_hasher = PasswordHasher(
        time_cost=settings.argon2_time_cost,
        memory_kib=settings.argon2_memory_kib,
        parallelism=settings.argon2_parallelism,
    )
    app.state.tokens = Tokens(
        secret=settings.jwt_secret.get_secret_value(),
        issuer=settings.jwt_issuer,
        access_ttl=timedelta(seconds=settings.access_token_ttl_seconds),
        refresh_ttl=timedelta(seconds=settings.refresh_token_ttl_seconds),
    )
    app.state.redis = build_redis(settings)
    app.state.snippet_cache = SnippetCache(
        app.state.redis,
        LRUCache(settings.cache_l1_capacity, ttl=settings.cache_l1_ttl_seconds),
        l2_ttl_seconds=settings.cache_l2_ttl_seconds,
    )
    # For enqueueing and reading job state only; tasks run in Celery workers.
    app.state.job_queue = JobQueue(create_celery(settings))
    app.state.search_index = SearchIndex(
        check_interval=settings.search_check_interval_seconds,
        fallback_interval=settings.search_fallback_rebuild_seconds,
    )

    register_exception_handlers(app)
    # Added last, so it wraps everything else: it must see every request and
    # catch any exception that escapes the app.
    app.add_middleware(RequestContextMiddleware)

    app.include_router(api_router)
    app.include_router(metrics.router)
    return app
