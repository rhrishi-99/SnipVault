"""Health endpoint."""

from __future__ import annotations

from fastapi import APIRouter

from app.api import V1_PREFIX
from app.api.schemas.health import HealthResponse
from app.services.health import check_health

router = APIRouter(prefix=V1_PREFIX, tags=["health"])


@router.get("/health", summary="Liveness check", response_model=HealthResponse)
async def get_health() -> HealthResponse:
    report = await check_health()
    return HealthResponse(status=report.status)
