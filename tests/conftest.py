"""Fixtures shared by every test package."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from app.core.config import Settings
from app.main import create_app

# Never connected to: the engine is lazy, and tests that need a real database
# use the `db_settings` fixture from tests/integration/conftest.py instead.
UNUSED_DATABASE_URL = "postgresql+asyncpg://unused:unused@127.0.0.1:1/unused"


@pytest.fixture
def settings() -> Settings:
    """Test settings that ignore any developer `.env` file."""
    return Settings(
        _env_file=None,
        environment="test",
        log_level="debug",
        log_json=False,
        database_url=SecretStr(UNUSED_DATABASE_URL),
    )


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """An HTTP client that calls the app in memory, with no server or network."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
