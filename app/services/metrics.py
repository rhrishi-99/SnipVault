"""Prometheus exposition of the app's metrics."""

from __future__ import annotations

from dataclasses import dataclass

from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from app.core.metrics import registry


@dataclass(frozen=True, slots=True)
class MetricsSnapshot:
    """Rendered metrics plus the content type Prometheus expects."""

    body: bytes
    content_type: str


async def render_metrics() -> MetricsSnapshot:
    """Render every metric in the app registry in Prometheus text format.

    Returns:
        The exposition body and its content type.
    """
    return MetricsSnapshot(body=generate_latest(registry), content_type=CONTENT_TYPE_LATEST)
