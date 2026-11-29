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
# Nothing listens on port 1: connecting fails at once, like a Redis outage.
UNREACHABLE_REDIS_URL = "redis://127.0.0.1:1/0"
TEST_JWT_SECRET = "test-secret-" + "x" * 40


def make_settings(**overrides: object) -> Settings:
    """Test settings: never read `.env`, and use the cheapest argon2 parameters."""
    values: dict[str, object] = {
        "environment": "test",
        "log_level": "debug",
        "log_json": False,
        "database_url": SecretStr(UNUSED_DATABASE_URL),
        "jwt_secret": SecretStr(TEST_JWT_SECRET),
        "redis_url": SecretStr(UNREACHABLE_REDIS_URL),
        "search_check_interval_seconds": 0,  # see index changes immediately
        "argon2_time_cost": 1,
        "argon2_memory_kib": 8,
        "argon2_parallelism": 1,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]  # values are validated by Settings itself


@pytest.fixture
def settings() -> Settings:
    return make_settings()


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """An HTTP client that calls the app in memory, with no server or network."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
