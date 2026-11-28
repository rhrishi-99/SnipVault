"""Prometheus scrape endpoint.

Served at ``/metrics`` (not under ``/v1``): it is an operations endpoint with a
format fixed by Prometheus, not part of the versioned API.
"""

from __future__ import annotations

from fastapi import APIRouter, Response

from app.services.metrics import render_metrics

router = APIRouter(tags=["ops"])


@router.get(
    "/metrics",
    summary="Prometheus metrics",
    response_model=None,
    response_class=Response,
    include_in_schema=False,
)
async def get_metrics() -> Response:
    snapshot = await render_metrics()
    return Response(content=snapshot.body, media_type=snapshot.content_type)
