"""The single Prometheus registry for the app, and the metrics registered on it.

Metrics are module-level because Prometheus collectors are process-wide by
design: registering the same name twice in one registry is an error. Every
metric is named ``snipvault_<subsystem>_<what>_<unit>`` and documented in
``docs/metrics.md``.
"""

from __future__ import annotations

from prometheus_client import (
    GC_COLLECTOR,
    PLATFORM_COLLECTOR,
    PROCESS_COLLECTOR,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
)

registry = CollectorRegistry(auto_describe=True)
for _collector in (PROCESS_COLLECTOR, PLATFORM_COLLECTOR, GC_COLLECTOR):
    registry.register(_collector)

HTTP_REQUESTS = Counter(
    "snipvault_http_requests_total",
    "HTTP requests handled, by method, route template, and status code.",
    ["method", "route", "status"],
    registry=registry,
)

HTTP_REQUEST_DURATION = Histogram(
    "snipvault_http_request_duration_seconds",
    "Time from receiving a request to sending its response, by method and route template.",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
    registry=registry,
)

AUTH_EVENTS = Counter(
    "snipvault_auth_events_total",
    "Authentication events: registered, login_succeeded, login_failed, token_refreshed, "
    "refresh_reuse_detected, logged_out.",
    ["event"],
    registry=registry,
)

RATE_LIMIT_REJECTIONS = Counter(
    "snipvault_ratelimit_rejections_total",
    "Requests rejected with 429, by limiter name.",
    ["limiter"],
    registry=registry,
)

CACHE_LOOKUPS = Counter(
    "snipvault_cache_lookups_total",
    "Snippet cache lookups by tier (l1 = in-process, l2 = Redis) and result "
    "(hit, miss, stale = present but outdated, error = Redis unavailable).",
    ["tier", "result"],
    registry=registry,
)

REDIS_ERRORS = Counter(
    "snipvault_redis_errors_total",
    "Redis operations that failed and were skipped (the app degrades instead of failing).",
    ["operation"],
    registry=registry,
)

SEARCH_INDEX_REBUILDS = Counter(
    "snipvault_search_index_rebuilds_total",
    "Times a process rebuilt its autocomplete index.",
    registry=registry,
)

SEARCH_INDEX_REBUILD_DURATION = Histogram(
    "snipvault_search_index_rebuild_duration_seconds",
    "Time to rebuild the autocomplete index from Postgres.",
    buckets=(0.001, 0.005, 0.01, 0.05, 0.1, 0.5, 1.0, 5.0),
    registry=registry,
)

# ---------------------------------------------------------------- database

DB_QUERY_DURATION = Histogram(
    "snipvault_db_query_duration_seconds",
    "Time per SQL statement, by operation (select, insert, update, delete, other).",
    ["operation"],
    buckets=(0.0005, 0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 1.0),
    registry=registry,
)

DB_POOL_CONNECTIONS = Gauge(
    "snipvault_db_pool_connections",
    "API connection pool at scrape time: in_use (checked out), idle (checked in), "
    "overflow (opened beyond pool_size).",
    ["state"],
    registry=registry,
)

# ---------------------------------------------------------------- background jobs

JOBS_ENQUEUED = Counter(
    "snipvault_jobs_enqueued_total",
    "Jobs the API put on the queue, by task.",
    ["task"],
    registry=registry,
)

JOBS_COMPLETED = Counter(
    "snipvault_jobs_completed_total",
    "Jobs finished by a worker, by task and outcome (succeeded, failed, retried). "
    "Exposed by the worker's own metrics endpoint.",
    ["task", "outcome"],
    registry=registry,
)

JOB_DURATION = Histogram(
    "snipvault_job_duration_seconds",
    "Time a worker spent running a job, by task. Exposed by the worker.",
    ["task"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0),
    registry=registry,
)
