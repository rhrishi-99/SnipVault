"""Celery entrypoint for the worker and Beat processes.

    uv run celery -A app.workers worker --pool=threads --loglevel=info
    uv run celery -A app.workers beat --loglevel=info

``-A app.workers`` makes Celery look for this ``app.workers.celery`` module and
its ``celery`` attribute. The app is built at import time from the
environment, so only the worker and Beat processes import this module. The
API enqueues tasks by name through its own Celery instance
(``app/core/celery.py``), and tests build a worker with ``register_tasks``.
"""

from __future__ import annotations

from celery.signals import worker_init

from app.core.celery import create_celery
from app.core.config import Settings
from app.core.logging import configure_logging
from app.workers.observability import serve_worker_metrics
from app.workers.tasks import register_tasks

_settings = Settings()
configure_logging(_settings.log_level, json=_settings.log_json)

celery = create_celery(_settings)
register_tasks(celery, _settings)


@worker_init.connect
def _start_metrics_server(**_: object) -> None:
    # worker processes only; Beat imports this module too and must not bind the port
    serve_worker_metrics(_settings.worker_metrics_port)
