"""Database fixtures: a real Postgres in Docker, migrated with Alembic.

One container per test session. Each test gets a session inside a
transaction that is rolled back afterwards, so tests never see each other's
rows. The fixtures are lazy: tests that don't ask for the database never
start the container.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool
from testcontainers.community.postgres import PostgresContainer

from app.core.config import Settings
from app.db.session import get_session
from app.main import create_app
from tests.conftest import make_settings

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def postgres_url() -> Iterator[str]:
    with PostgresContainer("postgres:16-alpine", driver="asyncpg") as container:
        yield container.get_connection_url()


@pytest.fixture(scope="session")
def alembic_config(postgres_url: str) -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.attributes["database_url"] = postgres_url
    return config


@pytest.fixture(scope="session")
def migrated_db(alembic_config: Config, postgres_url: str) -> str:
    """The container's URL, after every migration has been applied."""
    command.upgrade(alembic_config, "head")
    return postgres_url


@pytest.fixture
async def engine(migrated_db: str) -> AsyncIterator[AsyncEngine]:
    # NullPool: each test's event loop gets fresh connections (asyncpg
    # connections can't be shared across event loops).
    engine = create_async_engine(migrated_db, poolclass=NullPool)
    yield engine
    await engine.dispose()


@pytest.fixture
async def db_session(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """A session whose work is rolled back when the test ends.

    ``create_savepoint`` makes the session's own commit/rollback act on a
    savepoint inside the outer transaction, so code under test can commit
    (or hit an IntegrityError) normally and the outer rollback still undoes it.
    """
    async with engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
        )
        try:
            yield session
        finally:
            await session.close()
            await transaction.rollback()


@pytest.fixture
def db_settings(migrated_db: str) -> Settings:
    """Settings for a full app backed by the test database."""
    return make_settings(database_url=SecretStr(migrated_db))


@pytest.fixture
def db_app(db_settings: Settings, db_session: AsyncSession) -> FastAPI:
    """The real app, with every request using the test's rolled-back session."""
    app = create_app(db_settings)

    async def test_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_session] = test_session
    return app


@pytest.fixture
async def db_client(db_app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=db_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


TEST_PASSWORD = "correct horse battery staple"
SignUp = Callable[[str], Awaitable[dict[str, str]]]


@pytest.fixture
def sign_up(db_client: httpx.AsyncClient) -> SignUp:
    """Register and log in a user; returns their ``Authorization`` header."""

    async def sign_up(email: str) -> dict[str, str]:
        credentials = {"email": email, "password": TEST_PASSWORD}
        assert (await db_client.post("/v1/auth/register", json=credentials)).status_code == 201
        response = await db_client.post("/v1/auth/login", json=credentials)
        assert response.status_code == 200
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    return sign_up
