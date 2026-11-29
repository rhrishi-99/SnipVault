"""Database metrics: per-statement timing (via SQLAlchemy events) and pool usage."""

from __future__ import annotations

import time

from sqlalchemy import event
from sqlalchemy.engine import Connection, ExecutionContext
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.pool import QueuePool

from app.core.metrics import DB_POOL_CONNECTIONS, DB_QUERY_DURATION

_OPERATIONS = frozenset({"select", "insert", "update", "delete"})
_STARTS_KEY = "snipvault_query_starts"


def _operation(statement: str) -> str:
    first = statement.lstrip().split(None, 1)[0].lower() if statement.strip() else ""
    return first if first in _OPERATIONS else "other"


def instrument_engine(engine: AsyncEngine) -> None:
    """Record ``snipvault_db_query_duration_seconds`` for every statement ``engine`` runs.

    Timing hooks go on the sync engine underneath the async one, which is where
    SQLAlchemy's cursor events fire. A stack (not a single slot) per connection
    keeps nested executions correctly paired.
    """

    def before(
        conn: Connection,
        cursor: object,
        statement: str,
        parameters: object,
        context: ExecutionContext | None,
        executemany: bool,
    ) -> None:
        conn.info.setdefault(_STARTS_KEY, []).append(time.perf_counter())

    def after(
        conn: Connection,
        cursor: object,
        statement: str,
        parameters: object,
        context: ExecutionContext | None,
        executemany: bool,
    ) -> None:
        starts = conn.info.get(_STARTS_KEY)
        if starts:
            DB_QUERY_DURATION.labels(_operation(statement)).observe(
                time.perf_counter() - starts.pop()
            )

    event.listen(engine.sync_engine, "before_cursor_execute", before)
    event.listen(engine.sync_engine, "after_cursor_execute", after)


def record_pool_usage(engine: AsyncEngine) -> None:
    """Set ``snipvault_db_pool_connections`` from ``engine``'s pool; called at scrape time."""
    pool = engine.pool
    if not isinstance(pool, QueuePool):  # e.g. NullPool in workers: nothing to report
        return
    DB_POOL_CONNECTIONS.labels("in_use").set(pool.checkedout())
    DB_POOL_CONNECTIONS.labels("idle").set(pool.checkedin())
    DB_POOL_CONNECTIONS.labels("overflow").set(max(0, pool.overflow()))
