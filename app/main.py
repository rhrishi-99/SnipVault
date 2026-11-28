"""Application factory and ASGI entrypoint."""

from __future__ import annotations

from fastapi import FastAPI

from app.api.router import api_router


def create_app() -> FastAPI:
    """Build a fully configured FastAPI application.

    Tests call this to get a fresh app per test; the server uses ``app`` below.
    """
    app = FastAPI(title="SnipVault", version="0.1.0")
    app.include_router(api_router)
    return app


# Entrypoint for `uvicorn app.main:app`.
app = create_app()
