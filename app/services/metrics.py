"""Prometheus exposition of the app's metrics."""

from __future__ import annotations

from dataclasses import dataclass

from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.metrics import registry
from app.db.instrumentation import record_pool_usage


@dataclass(frozen=True, slots=True)
class MetricsSnapshot:
    """Rendered metrics plus the content type Prometheus expects."""

    body: bytes
    content_type: str


async def render_metrics(engine: AsyncEngine) -> MetricsSnapshot:
    """Render every metric in the app registry in Prometheus text format.

    Gauges that describe current state (the connection pool) are refreshed
    first, so each scrape sees the pool as it is now.

    Returns:
        The exposition body and its content type.
    """
    record_pool_usage(engine)
    return MetricsSnapshot(body=generate_latest(registry), content_type=CONTENT_TYPE_LATEST)
