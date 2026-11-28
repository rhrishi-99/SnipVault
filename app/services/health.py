"""Health checks for the running service.

Today this only confirms the process can serve requests (liveness). Once the
database and Redis exist, readiness checks for them belong here too.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class HealthReport:
    """Result of a health check, independent of how the API presents it."""

    status: Literal["ok"]


async def check_health() -> HealthReport:
    """Report whether the service is able to handle requests.

    Returns:
        A report whose ``status`` is ``"ok"`` when the service is healthy.
    """
    return HealthReport(status="ok")
