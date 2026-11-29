"""Prometheus scrape endpoint.

Served at ``/metrics`` (not under ``/v1``): it is an operations endpoint with a
format fixed by Prometheus, not part of the versioned API.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response

from app.core.rate_limit import rate_limit
from app.services.metrics import render_metrics

router = APIRouter(tags=["ops"])


@router.get(
    "/metrics",
    summary="Prometheus metrics",
    response_model=None,
    response_class=Response,
    include_in_schema=False,
    # Prometheus scrapes every ~15 s; this allows that many times over while
    # stopping anyone from hammering an endpoint that serializes every metric.
    dependencies=[Depends(rate_limit("metrics", capacity=30, per_seconds=60))],
)
async def get_metrics(request: Request) -> Response:
    snapshot = await render_metrics(request.app.state.engine)
    return Response(content=snapshot.body, media_type=snapshot.content_type)
