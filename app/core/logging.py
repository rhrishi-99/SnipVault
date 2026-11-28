"""structlog configuration.

Every log line is a structured event. Values bound with
``structlog.contextvars.bind_contextvars`` (the request middleware binds
``request_id``) are merged into every line logged during that request.
"""

from __future__ import annotations

import logging

import structlog

from app.core.config import LogLevel


def configure_logging(level: LogLevel, *, json: bool) -> None:
    """Configure structlog for the whole process.

    Args:
        level: Minimum level to emit.
        json: Render JSON lines when true, colored console output otherwise.
    """
    renderer: structlog.types.Processor = (
        structlog.processors.JSONRenderer() if json else structlog.dev.ConsoleRenderer()
    )
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            logging.getLevelNamesMapping()[level.upper()]
        ),
        cache_logger_on_first_use=False,
    )
