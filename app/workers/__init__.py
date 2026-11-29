"""Background jobs. The Celery CLI entrypoint is ``app.workers.celery``.

Deliberately empty: importing this package (e.g. ``app.workers.tasks`` in
tests) must not build a worker from environment settings.
"""

from __future__ import annotations
