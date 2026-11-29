"""Engine and session handling.

The engine (with its connection pool) is created once per app by
``create_app`` and stored on ``app.state``; routes get a session per request
through the ``get_session`` dependency. Nothing here is a module-level global.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import Settings
from app.db.instrumentation import instrument_engine


def build_engine(settings: Settings) -> AsyncEngine:
    """Create the async engine. No connection is opened until first use.

    Args:
        settings: Supplies the database URL and pool sizing.

    Returns:
        An engine with a connection pool that checks connections before use.
    """
    engine = create_async_engine(
        settings.database_url.get_secret_value(),
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_pre_ping=True,  # transparently replace connections the server has closed
        echo=settings.db_echo,
    )
    instrument_engine(engine)
    return engine


def build_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Session factory bound to ``engine``.

    ``expire_on_commit=False`` keeps loaded attributes usable after commit,
    which async code needs: re-loading them would require another await.
    """
    return async_sessionmaker(engine, expire_on_commit=False)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one session per request, closed afterwards.

    Services decide when to commit; anything uncommitted is rolled back on close.
    """
    sessionmaker: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    async with sessionmaker() as session:
        yield session
