"""Database and worker metrics, through the real app."""

from __future__ import annotations

import socket
import urllib.request

import httpx
from sqlalchemy import delete

from app.core.config import Settings
from app.core.metrics import registry
from app.db.models import User
from app.main import create_app
from app.workers.observability import serve_worker_metrics
from tests.integration.conftest import TEST_PASSWORD


def query_count(operation: str) -> float:
    labels = {"operation": operation}
    return registry.get_sample_value("snipvault_db_query_duration_seconds_count", labels) or 0.0


async def test_sql_statements_are_timed_by_operation(db_settings: Settings) -> None:
    # Through the real app engine (not the tests' rolled-back session), so this
    # also proves build_engine() attaches the instrumentation.
    app = create_app(db_settings)
    before = {op: query_count(op) for op in ("select", "insert", "update")}
    credentials = {"email": "obs-timing@example.com", "password": TEST_PASSWORD}
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            await client.post("/v1/auth/register", json=credentials)  # INSERT
            token = (await client.post("/v1/auth/login", json=credentials)).json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}
            body = {"title": "t", "code": "x", "language": "python", "visibility": "public"}
            created = await client.post("/v1/snippets", json=body, headers=headers)
            await client.get(f"/v1/snippets/{created.json()['id']}")  # the view-count UPDATE
        async with app.state.sessionmaker() as session:
            await session.execute(delete(User).where(User.email == credentials["email"]))
            await session.commit()

    assert all(query_count(op) > before[op] for op in before), before


async def test_metrics_report_the_connection_pool(db_client: httpx.AsyncClient) -> None:
    text = (await db_client.get("/metrics")).text

    for state in ("in_use", "idle", "overflow"):
        assert f'snipvault_db_pool_connections{{state="{state}"}}' in text


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


def test_worker_serves_metrics_on_its_own_port() -> None:
    port = free_port()
    server = serve_worker_metrics(port)
    assert server is not None
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as response:
            text = response.read().decode()
    finally:
        server.shutdown()
        server.server_close()

    assert "snipvault_jobs_completed_total" in text


def test_worker_metrics_can_be_disabled() -> None:
    assert serve_worker_metrics(0) is None
