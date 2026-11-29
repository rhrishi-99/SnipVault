# Metrics

All metrics live in the single registry in `app/core/metrics.py` and are named
`snipvault_<subsystem>_<what>_<unit>`. Two processes expose them:

| Process | Endpoint | Exposes |
|---|---|---|
| API | `GET /metrics` (rate-limited, not in the OpenAPI schema) | everything except the worker-only job metrics |
| Celery worker | `http://<worker>:9101/` (`SNIPVAULT_WORKER_METRICS_PORT`) | job metrics, its database timings |

A test fails if a metric is added without a row here, or if the dashboard or an alert rule
names a metric that doesn't exist.

## HTTP

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `snipvault_http_requests_total` | counter | `method`, `route`, `status` | Requests handled |
| `snipvault_http_request_duration_seconds` | histogram | `method`, `route` | Time to respond |
| `snipvault_ratelimit_rejections_total` | counter | `limiter` | Requests rejected with 429 |

`route` is the route **template** (`/v1/snippets/{snippet_id}`), never the raw URL, so the
number of series stays fixed however many snippets exist. Unmatched requests share
`<unmatched>`.

## Auth

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `snipvault_auth_events_total` | counter | `event` | `registered`, `login_succeeded`, `login_failed`, `token_refreshed`, `refresh_reuse_detected`, `logged_out` |

## Cache, Redis, search

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `snipvault_cache_lookups_total` | counter | `tier` (`l1`, `l2`), `result` (`hit`, `miss`, `stale`, `error`) | Snippet cache lookups |
| `snipvault_redis_errors_total` | counter | `operation` | Redis calls that failed and were skipped (degraded mode) |
| `snipvault_search_index_rebuilds_total` | counter | | Autocomplete index rebuilds |
| `snipvault_search_index_rebuild_duration_seconds` | histogram | | Time per rebuild |

## Database

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `snipvault_db_query_duration_seconds` | histogram | `operation` (`select`, `insert`, `update`, `delete`, `other`) | Time per SQL statement (SQLAlchemy cursor events) |
| `snipvault_db_pool_connections` | gauge | `state` (`in_use`, `idle`, `overflow`) | API connection pool, read at scrape time |

## Background jobs

| Metric | Type | Labels | Exposed by | Meaning |
|---|---|---|---|---|
| `snipvault_jobs_enqueued_total` | counter | `task` | API | Jobs put on the queue |
| `snipvault_jobs_completed_total` | counter | `task`, `outcome` (`succeeded`, `failed`, `retried`) | worker | Jobs finished |
| `snipvault_job_duration_seconds` | histogram | `task` | worker | Time spent running a job |

Also exported by both: the standard `process_*`, `python_info`, and `python_gc_*` metrics.

## Useful queries

```promql
# Requests per second, by route
sum by (route) (rate(snipvault_http_requests_total[5m]))

# Share of requests that are server errors
sum(rate(snipvault_http_requests_total{status=~"5.."}[5m]))
  / sum(rate(snipvault_http_requests_total[5m]))

# 95th-percentile latency, by route
histogram_quantile(0.95,
  sum by (le, route) (rate(snipvault_http_request_duration_seconds_bucket[5m])))

# Cache hit ratio, by tier
sum by (tier) (rate(snipvault_cache_lookups_total{result="hit"}[5m]))
  / sum by (tier) (rate(snipvault_cache_lookups_total[5m]))

# Slowest kind of SQL statement (p95)
histogram_quantile(0.95,
  sum by (le, operation) (rate(snipvault_db_query_duration_seconds_bucket[5m])))
```
