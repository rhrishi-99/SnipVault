"""Collects every endpoint router under the ``/v1`` prefix."""

from __future__ import annotations

from fastapi import APIRouter

from app.api import health

api_router = APIRouter(prefix="/v1")
api_router.include_router(health.router)
