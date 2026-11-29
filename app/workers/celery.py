"""Celery entrypoint for the worker and Beat processes.

    uv run celery -A app.workers worker --loglevel=info   (add --pool=solo on Windows)
    uv run celery -A app.workers beat --loglevel=info

``-A app.workers`` makes Celery look for this ``app.workers.celery`` module and
its ``celery`` attribute. The app is built at import time from the
environment, so only the worker and Beat processes import this module. The
API enqueues tasks by name through its own Celery instance
(``app/core/celery.py``), and tests build a worker with ``register_tasks``.
"""

from __future__ import annotations

from app.core.celery import create_celery
from app.core.config import Settings
from app.core.logging import configure_logging
from app.workers.tasks import register_tasks

_settings = Settings()
configure_logging(_settings.log_level, json=_settings.log_json)

celery = create_celery(_settings)
register_tasks(celery, _settings)
