"""Celery tasks: thin synchronous wrappers around async service functions.

Each task runs ``asyncio.run(...)`` on a service function with a fresh engine
using ``NullPool``: pooled asyncpg connections are bound to the event loop
that opened them, and each ``asyncio.run`` starts a new loop, so connections
must not outlive one task. Business logic stays in ``app/services``.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable

import structlog
from celery import Celery
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.celery import EXPORT_TASK, PURGE_REFRESH_TOKENS_TASK, PURGE_SHARE_LINKS_TASK
from app.core.config import Settings
from app.db.instrumentation import instrument_engine
from app.services.exports import ExportDocument, build_export
from app.services.maintenance import purge_refresh_tokens, purge_share_links
from app.workers.observability import connect_task_signals

log = structlog.get_logger(__name__)


def register_tasks(celery: Celery, settings: Settings) -> None:
    """Attach every task to ``celery``, using ``settings`` for database access.

    A function rather than module-level decorators, so tests can build a
    worker with test settings instead of whatever the environment holds.
    ``shared=False`` keeps each task on this app only; Celery's default
    registers tasks in *every* app in the process, so a second app would
    silently keep the first one's tasks (and settings).
    """
    connect_task_signals()

    def run[T](work: Callable[[AsyncSession], Awaitable[T]]) -> T:
        async def main() -> T:
            engine = create_async_engine(
                settings.database_url.get_secret_value(), poolclass=NullPool
            )
            instrument_engine(engine)
            try:
                async with async_sessionmaker(engine, expire_on_commit=False)() as session:
                    return await work(session)
            finally:
                await engine.dispose()

        return asyncio.run(main())

    @celery.task(name=EXPORT_TASK, shared=False)
    def export_snippets(user_id: str) -> ExportDocument:
        document = run(lambda session: build_export(session, uuid.UUID(user_id)))
        log.info("export_built", snippets=len(document["snippets"]))
        return document

    @celery.task(name=PURGE_SHARE_LINKS_TASK, shared=False)
    def purge_expired_share_links() -> int:
        return run(purge_share_links)

    @celery.task(name=PURGE_REFRESH_TOKENS_TASK, shared=False)
    def purge_expired_refresh_tokens() -> int:
        return run(purge_refresh_tokens)
