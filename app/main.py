"""Application factory and ASGI entrypoint."""

from __future__ import annotations

from fastapi import FastAPI

from app.api import metrics
from app.api.router import api_router
from app.core.config import Settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build a fully configured FastAPI application.

    Args:
        settings: Settings to use; read from the environment when omitted.
            Tests pass their own.

    Returns:
        The configured app. Tests call this for a fresh app per test; the
        server uses the module-level ``app`` below.
    """
    settings = settings or Settings()
    configure_logging(settings.log_level, json=settings.log_json)

    app = FastAPI(title="SnipVault", version="0.1.0")
    app.state.settings = settings
    register_exception_handlers(app)
    # Added last, so it wraps everything else: it must see every request and
    # catch any exception that escapes the app.
    app.add_middleware(RequestContextMiddleware)

    app.include_router(api_router)
    app.include_router(metrics.router)
    return app


# Entrypoint for `uvicorn app.main:app`.
app = create_app()
