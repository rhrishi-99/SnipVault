"""Response models for the health endpoint."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    """Body returned by ``GET /v1/health``."""

    status: Literal["ok"]
