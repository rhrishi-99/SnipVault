from __future__ import annotations

from app.core.celery import create_celery
from tests.conftest import make_settings


def test_worker_leaves_stdout_alone_so_json_logs_stay_json() -> None:
    # Regression: by default Celery captures stdout and re-logs each line as
    # "[timestamp: WARNING/MainProcess] {...}", so the worker's structlog JSON
    # was mislabelled as warnings and no longer parseable as JSON.
    celery = create_celery(make_settings())

    assert celery.conf.worker_redirect_stdouts is False
