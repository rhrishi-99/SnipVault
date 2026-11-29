"""Worker metrics and log context, driven by Celery's task signals.

For every task the worker:
- binds ``task``, ``task_id``, and the enqueuing request's ``request_id`` into
  the structlog context, so a job's log lines can be joined to the API
  request that started it;
- records ``snipvault_job_duration_seconds`` and
  ``snipvault_jobs_completed_total{outcome}``.

The worker serves these on its own HTTP port (``worker_metrics_port``),
because it's a separate process from the API. That assumes one worker
process per container: run Celery with ``--pool=threads`` (or ``solo``), not
the default prefork pool, whose child processes would each keep their own
counters.
"""

from __future__ import annotations

import time
from wsgiref.simple_server import WSGIServer

import structlog
from celery import Task, signals
from prometheus_client import start_http_server

from app.core.celery import REQUEST_ID_HEADER
from app.core.metrics import JOB_DURATION, JOBS_COMPLETED, registry

log = structlog.get_logger(__name__)

_STARTED_AT = "_snipvault_started_at"


def _on_prerun(task_id: str, task: Task, **_: object) -> None:  # type: ignore[type-arg]  # Task's type parameters would bring in Any
    structlog.contextvars.clear_contextvars()
    request_id = getattr(task.request, REQUEST_ID_HEADER, None) or None
    structlog.contextvars.bind_contextvars(task=task.name, task_id=task_id, request_id=request_id)
    setattr(task.request, _STARTED_AT, time.perf_counter())
    log.info("job_started")


def _on_postrun(task: Task, state: str | None = None, **_: object) -> None:  # type: ignore[type-arg]  # see above
    started = getattr(task.request, _STARTED_AT, None)
    if started is not None:
        JOB_DURATION.labels(task.name).observe(time.perf_counter() - started)
    outcome = {"SUCCESS": "succeeded", "RETRY": "retried"}.get(state or "", "failed")
    JOBS_COMPLETED.labels(task.name, outcome).inc()
    log.info("job_finished", outcome=outcome)
    structlog.contextvars.clear_contextvars()


def connect_task_signals() -> None:
    """Hook the handlers into Celery's (process-wide) task signals, once.

    ``dispatch_uid`` makes repeated calls harmless: tests build several apps.
    """
    signals.task_prerun.connect(_on_prerun, weak=False, dispatch_uid="snipvault-prerun")
    signals.task_postrun.connect(_on_postrun, weak=False, dispatch_uid="snipvault-postrun")


def serve_worker_metrics(port: int) -> WSGIServer | None:
    """Expose the metrics registry over HTTP on ``port``; 0 disables it.

    Returns:
        The running server (tests shut it down), or None when disabled.
    """
    if not port:
        return None
    server, _thread = start_http_server(port, registry=registry)
    log.info("worker_metrics_serving", port=port)
    return server
