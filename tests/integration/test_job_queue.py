"""JobQueue failure handling and the worker CLI entrypoint."""

from __future__ import annotations

import importlib
import sys
import time
import uuid

import pytest
from pydantic import SecretStr
from redis.asyncio import Redis

from app.core.celery import EXPORT_TASK, JobQueue, QueueUnavailableError, create_celery
from app.core.config import Settings
from app.core.errors import ServiceUnavailableError
from app.services.exports import export_status
from tests.conftest import TEST_JWT_SECRET, UNREACHABLE_REDIS_URL, make_settings


@pytest.fixture
def dead_queue() -> JobQueue:
    return JobQueue(create_celery(make_settings(redis_url=SecretStr(UNREACHABLE_REDIS_URL))))


async def test_enqueue_fails_fast_when_the_broker_is_down(dead_queue: JobQueue) -> None:
    start = time.perf_counter()

    with pytest.raises(QueueUnavailableError):
        await dead_queue.enqueue(EXPORT_TASK, ["someone"], job_id=str(uuid.uuid4()))

    # No publish retries: the API can answer 503 promptly instead of hanging.
    assert time.perf_counter() - start < 5


async def test_status_fails_cleanly_when_the_result_store_is_down(dead_queue: JobQueue) -> None:
    with pytest.raises(QueueUnavailableError):
        await dead_queue.status(str(uuid.uuid4()))


async def test_export_status_is_503_when_only_the_queue_is_down(
    dead_queue: JobQueue, clean_redis: str
) -> None:
    # Ownership lookup works (Redis client fine) but the result store doesn't.
    user_id, job_id = uuid.uuid4(), str(uuid.uuid4())
    redis = Redis.from_url(clean_redis, decode_responses=True)
    await redis.set(f"snipvault:export:{job_id}", str(user_id))

    with pytest.raises(ServiceUnavailableError):
        await export_status(dead_queue, redis, job_id, user_id)
    await redis.aclose()


def test_worker_entrypoint_builds_an_app_with_every_task(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    # What `celery -A app.workers worker` imports. It reads the environment, so
    # give it one (and no .env) and import it fresh.
    monkeypatch.chdir(sys.prefix)  # a directory with no .env file
    monkeypatch.setenv("SNIPVAULT_DATABASE_URL", settings.database_url.get_secret_value())
    monkeypatch.setenv("SNIPVAULT_REDIS_URL", UNREACHABLE_REDIS_URL)
    monkeypatch.setenv("SNIPVAULT_JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("SNIPVAULT_LOG_JSON", "false")
    sys.modules.pop("app.workers.celery", None)

    module = importlib.import_module("app.workers.celery")

    assert EXPORT_TASK in module.celery.tasks
    assert module.celery.conf.task_acks_late is True
