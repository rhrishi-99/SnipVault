"""Celery configuration, shared by the API (which enqueues) and the worker (which runs).

The API never imports the worker's task code: it sends tasks *by name* with
``send_task``, so importing the API doesn't build a worker, read worker
settings, or connect to the broker. The worker's app lives in ``app.workers``.

Reliability settings:
- ``task_acks_late``: a task is acknowledged only after it finishes, so a
  worker crash mid-task means the broker redelivers it. Tasks must therefore
  be safe to run twice (exports are read-only; purges are idempotent).
- ``worker_prefetch_multiplier=1``: a worker reserves one task at a time, so a
  long export doesn't hold queued tasks hostage.
- Publishing doesn't retry: if Redis is down, the API answers 503 at once
  instead of stalling the request.
"""

from __future__ import annotations

import asyncio

from celery import Celery
from celery.result import AsyncResult
from celery.schedules import crontab
from kombu.exceptions import OperationalError
from redis.exceptions import RedisError

from app.core.config import Settings
from app.core.errors import current_request_id
from app.core.metrics import JOBS_ENQUEUED

EXPORT_TASK = "snipvault.export_snippets"
PURGE_SHARE_LINKS_TASK = "snipvault.purge_expired_share_links"
PURGE_REFRESH_TOKENS_TASK = "snipvault.purge_expired_refresh_tokens"
# Celery message header carrying the ID of the request that enqueued a job.
REQUEST_ID_HEADER = "snipvault_request_id"


def create_celery(settings: Settings) -> Celery:
    """Build a configured Celery app. Doesn't connect to anything until used.

    Args:
        settings: Supplies the Redis URL, timeouts, and result lifetime.
    """
    url = settings.redis_url.get_secret_value()
    celery = Celery("snipvault", broker=url, backend=url)
    timeout = settings.redis_timeout_seconds
    celery.conf.update(
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        timezone="UTC",
        enable_utc=True,
        task_track_started=True,  # report "running", not just "pending"
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        # Let structlog's JSON lines reach stdout as-is. By default Celery captures
        # stdout and re-logs every line as a WARNING, breaking the JSON.
        worker_redirect_stdouts=False,
        result_expires=settings.export_result_ttl_seconds,
        task_publish_retry=False,
        broker_connection_timeout=timeout,
        broker_connection_retry_on_startup=True,
        broker_transport_options={"socket_timeout": timeout, "socket_connect_timeout": timeout},
        redis_socket_timeout=timeout,
        # The Redis result backend otherwise retries 20 times, a second apart, before
        # failing: a status check during an outage would hang ~20 s, not answer 503.
        result_backend_transport_options={"retry_policy": {"max_retries": 0}},
        redis_socket_connect_timeout=timeout,
        beat_schedule={
            "purge-expired-share-links": {
                "task": PURGE_SHARE_LINKS_TASK,
                "schedule": crontab(minute="0"),  # hourly
            },
            "purge-expired-refresh-tokens": {
                "task": PURGE_REFRESH_TOKENS_TASK,
                "schedule": crontab(minute="30", hour="3"),  # daily, 03:30 UTC
            },
        },
    )
    return celery


class QueueUnavailableError(Exception):
    """The broker or result store (Redis) couldn't be reached."""


class JobQueue:
    """The API's handle on Celery: enqueue tasks by name and read their state.

    The rest of the app uses this instead of Celery's own types, which the
    type stubs can't express without ``Any``. Celery's client is blocking
    network I/O, so every call runs in a worker thread.
    """

    def __init__(self, celery: Celery) -> None:
        self._celery = celery

    async def enqueue(self, task_name: str, args: list[str], *, job_id: str) -> None:
        """Send ``task_name(*args)`` to the queue under the ID ``job_id``.

        Raises:
            QueueUnavailableError: If the broker can't be reached.
        """
        # The enqueuing request's ID travels in a message header, so the worker's
        # log lines for this job carry the same request_id as the API's.
        headers = {REQUEST_ID_HEADER: current_request_id() or ""}
        try:
            await asyncio.to_thread(
                self._celery.send_task, task_name, args=args, task_id=job_id, headers=headers
            )
        # RuntimeError: sending also prepares the result backend, which raises it
        # once it gives up reconnecting (see `status`).
        except (OperationalError, RedisError, OSError, RuntimeError) as exc:
            raise QueueUnavailableError(str(exc)) from exc
        JOBS_ENQUEUED.labels(task_name).inc()

    async def status(self, job_id: str) -> tuple[str, object]:
        """``(celery_state, result)``; the result is None until the state is SUCCESS.

        Never waits for the job: one read of the result store.

        Raises:
            QueueUnavailableError: If the result store can't be reached.
        """

        def read() -> tuple[str, object]:
            result: AsyncResult[object] = AsyncResult(job_id, app=self._celery)
            state = result.state
            return state, result.result if state == "SUCCESS" else None

        try:
            return await asyncio.to_thread(read)
        # RuntimeError: what Celery's Redis result backend raises once it gives up
        # reconnecting ("Retry limit exceeded"). Caught only around this one call.
        except (OperationalError, RedisError, OSError, RuntimeError) as exc:
            raise QueueUnavailableError(str(exc)) from exc
