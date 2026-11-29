# Metrics

Prometheus scrapes `GET /metrics`. All metrics live in the single registry in
`app/core/metrics.py`, and every app metric is named `snipvault_<subsystem>_<what>_<unit>`.

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `snipvault_http_requests_total` | counter | `method`, `route`, `status` | HTTP requests handled |
| `snipvault_http_request_duration_seconds` | histogram | `method`, `route` | Time to respond |
| `snipvault_ratelimit_rejections_total` | counter | `limiter` | Requests rejected with 429 |
| `snipvault_cache_lookups_total` | counter | `tier` (`l1`, `l2`), `result` (`hit`, `miss`, `stale`, `error`) | Snippet cache lookups |
| `snipvault_redis_errors_total` | counter | `operation` | Redis calls that failed and were skipped |
| `snipvault_search_index_rebuilds_total` | counter | | Autocomplete index rebuilds |
| `snipvault_search_index_rebuild_duration_seconds` | histogram | | Time per rebuild |
| `snipvault_auth_events_total` | counter | `event` | `registered`, `login_succeeded`, `login_failed`, `token_refreshed`, `refresh_reuse_detected`, `logged_out` |

Alert on `rate(snipvault_auth_events_total{event="refresh_reuse_detected"}[5m]) > 0`: each one
is a likely stolen token. A spike in `login_failed` suggests password guessing.

**`route` is the route template** (`/v1/snippets/{id}`), never the raw URL, so the number of
label values stays fixed no matter how many snippets exist. Requests that match no route share
the label `<unmatched>`.

Also exported: the standard `process_*`, `python_info`, and `python_gc_*` metrics.

## Useful queries

```promql
# Requests per second, by route
sum by (route) (rate(snipvault_http_requests_total[5m]))

# Share of requests that are server errors
sum(rate(snipvault_http_requests_total{status=~"5.."}[5m]))
  / sum(rate(snipvault_http_requests_total[5m]))

# 95th percentile latency, by route
histogram_quantile(0.95,
  sum by (le, route) (rate(snipvault_http_request_duration_seconds_bucket[5m])))
```
