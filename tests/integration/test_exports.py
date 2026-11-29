"""Export jobs end to end: API → Redis queue → a real Celery worker → Postgres → API.

The worker runs in a background thread (Celery's ``start_worker``, solo pool)
with its own database connections, so these tests use committed data and
clean it up afterwards, instead of the usual rolled-back test session.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Iterator

import httpx
import pytest
import structlog
from celery.contrib.testing.worker import start_worker
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import delete
from structlog.testing import capture_logs

from app.core.celery import (
    EXPORT_TASK,
    PURGE_REFRESH_TOKENS_TASK,
    PURGE_SHARE_LINKS_TASK,
    JobQueue,
    create_celery,
)
from app.core.config import Settings
from app.core.metrics import registry
from app.db.models import User
from app.main import create_app
from app.workers.tasks import register_tasks
from tests.conftest import UNREACHABLE_REDIS_URL
from tests.integration.conftest import TEST_PASSWORD, MakeApp, SignUp

EMAIL_PREFIX = "export-test-"


@pytest.fixture
def worker(db_settings: Settings) -> Iterator[None]:
    celery = create_celery(db_settings)
    register_tasks(celery, db_settings)
    with start_worker(celery, pool="solo", perform_ping_check=False, shutdown_timeout=10):
        yield


@pytest.fixture
async def committed_app(db_settings: Settings) -> AsyncIterator[FastAPI]:
    """An app using real sessions, so the worker can see what it writes."""
    app = create_app(db_settings)
    async with app.router.lifespan_context(app):
        yield app
        async with app.state.sessionmaker() as session:
            await session.execute(delete(User).where(User.email.like(f"{EMAIL_PREFIX}%")))
            await session.commit()


@pytest.fixture
async def client(committed_app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=committed_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def login_new_user(client: httpx.AsyncClient) -> dict[str, str]:
    credentials = {
        "email": f"{EMAIL_PREFIX}{uuid.uuid4().hex[:8]}@example.com",
        "password": TEST_PASSWORD,
    }
    assert (await client.post("/v1/auth/register", json=credentials)).status_code == 201
    token = (await client.post("/v1/auth/login", json=credentials)).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def wait_for(
    client: httpx.AsyncClient, url: str, headers: dict[str, str]
) -> dict[str, object]:
    """Poll a job until it finishes, as a client would (never blocking the server)."""
    for _ in range(150):
        body: dict[str, object] = (await client.get(url, headers=headers)).json()
        if body["status"] in {"succeeded", "failed"}:
            return body
        await asyncio.sleep(0.1)
    raise AssertionError(f"job didn't finish: {body}")


async def test_export_runs_in_the_worker_and_returns_every_snippet(
    worker: None, client: httpx.AsyncClient
) -> None:
    headers = await login_new_user(client)
    for title in ("First", "Second"):
        body = {"title": title, "code": f"# {title}", "language": "python", "tags": ["demo"]}
        await client.post("/v1/snippets", json=body, headers=headers)

    started = await client.post("/v1/exports", headers=headers)

    assert started.status_code == 202
    status_url = started.json()["status_url"]
    assert started.headers["location"] == status_url
    finished = await wait_for(client, status_url, headers)
    assert finished["status"] == "succeeded"
    document = finished["result"]
    assert isinstance(document, dict)
    assert document["format_version"] == 1
    assert [s["title"] for s in document["snippets"]] == ["First", "Second"]  # oldest first
    assert document["snippets"][0]["tags"] == ["demo"]


async def test_jobs_are_private_to_their_owner(worker: None, client: httpx.AsyncClient) -> None:
    ada = await login_new_user(client)
    bob = await login_new_user(client)
    status_url = (await client.post("/v1/exports", headers=ada)).json()["status_url"]

    assert (await client.get(status_url, headers=bob)).status_code == 404
    assert (await client.get(f"/v1/exports/{uuid.uuid4()}", headers=ada)).status_code == 404
    assert (await client.get(status_url)).status_code == 401


async def test_scheduled_purge_tasks_run_in_the_worker(
    worker: None, committed_app: FastAPI, client: httpx.AsyncClient
) -> None:
    # Beat sends these by name on a schedule; sending them by hand proves the
    # worker has them registered and they complete.
    queue: JobQueue = committed_app.state.job_queue
    for task in (PURGE_SHARE_LINKS_TASK, PURGE_REFRESH_TOKENS_TASK):
        job_id = str(uuid.uuid4())
        await queue.enqueue(task, [], job_id=job_id)
        for _ in range(150):
            state, result = await queue.status(job_id)
            if state == "SUCCESS":
                break
            await asyncio.sleep(0.1)
        assert state == "SUCCESS", task
        assert isinstance(result, int)


def test_beat_schedules_the_purges_and_the_worker_knows_every_task(db_settings: Settings) -> None:
    celery = create_celery(db_settings)
    register_tasks(celery, db_settings)

    scheduled = {entry["task"] for entry in celery.conf.beat_schedule.values()}

    assert scheduled == {PURGE_SHARE_LINKS_TASK, PURGE_REFRESH_TOKENS_TASK}
    assert {EXPORT_TASK, *scheduled} <= set(celery.tasks)


async def test_export_answers_503_when_the_queue_is_down(
    make_db_app: MakeApp, db_settings: Settings, sign_up: SignUp
) -> None:
    headers = await sign_up("ada@example.com")
    down = make_db_app(
        db_settings.model_copy(update={"redis_url": SecretStr(UNREACHABLE_REDIS_URL)})
    )
    transport = httpx.ASGITransport(app=down)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        start = await client.post("/v1/exports", headers=headers)
        status = await client.get(f"/v1/exports/{uuid.uuid4()}", headers=headers)

    assert start.status_code == status.status_code == 503
    assert start.headers["retry-after"] == "30"


# ------------------------------------------------------------------ observability


async def test_job_logs_carry_the_enqueuing_request_id_and_job_metrics_are_recorded(
    worker: None, client: httpx.AsyncClient
) -> None:
    headers = await login_new_user(client)
    labels = {"task": EXPORT_TASK, "outcome": "succeeded"}
    completed_before = registry.get_sample_value("snipvault_jobs_completed_total", labels) or 0.0
    enqueued_before = (
        registry.get_sample_value("snipvault_jobs_enqueued_total", {"task": EXPORT_TASK}) or 0.0
    )

    with capture_logs(processors=[structlog.contextvars.merge_contextvars]) as logs:
        started = await client.post("/v1/exports", headers=headers)
        await wait_for(client, started.json()["status_url"], headers)

    request_id = started.headers["x-request-id"]
    [built] = [entry for entry in logs if entry["event"] == "export_built"]
    assert built["request_id"] == request_id  # the API request that enqueued it
    assert built["task_id"] == started.json()["job_id"]
    assert registry.get_sample_value("snipvault_jobs_enqueued_total", {"task": EXPORT_TASK}) == (
        enqueued_before + 1
    )
    assert registry.get_sample_value("snipvault_jobs_completed_total", labels) == (
        completed_before + 1
    )
    duration = registry.get_sample_value(
        "snipvault_job_duration_seconds_count", {"task": EXPORT_TASK}
    )
    assert duration is not None
    assert duration >= 1
