# Observability

Three signals, each answering a different question:

| Signal | Answers | Where |
|---|---|---|
| **Metrics** | "Is something wrong, and how much?" | Prometheus → Grafana dashboard, alert rules |
| **Logs** | "What exactly happened to this request or job?" | structlog JSON lines, joined by `request_id` |
| **Health** | "Is the process alive?" | `GET /v1/health`, Prometheus `up` |

## Running it locally

```bash
SNIPVAULT_PROMETHEUS_CONFIG=prometheus.host.yml docker compose --profile observability up -d prometheus grafana
uv run uvicorn app.main:create_app --factory --no-access-log              # API on :8000
uv run celery -A app.workers worker --pool=threads --loglevel=info         # worker metrics on :9101
```

- Grafana: <http://localhost:3000>. The **SnipVault** dashboard is the home page (read-only,
  no login locally).
- Prometheus: <http://localhost:9090> (Status → Targets should show both jobs `UP`).

Prometheus reaches the processes on the host through `host.docker.internal`: start it with
`SNIPVAULT_PROMETHEUS_CONFIG=prometheus.host.yml` for that setup. With the full stack in
Docker (`docker compose --profile observability up --build`), the default config scrapes the
`api` and `worker` containers directly.

## The dashboard

Generated from code (`ops/grafana/dashboard.py`). Edit that, then regenerate:

```bash
uv run python ops/grafana/dashboard.py > ops/grafana/dashboards/snipvault.json
```

Tests fail if the committed JSON is stale or queries a metric that doesn't exist.

| Row | Panels |
|---|---|
| Health | API up, worker up |
| Traffic | requests/s by route; 5xx share; latency p50/p95/p99; p95 by route |
| Cache and search | hit ratio by tier; lookups by tier and result; index rebuilds; Redis errors |
| Security | auth events (incl. refresh-token reuse); 429s by limiter |
| Database | query p95 by operation; connection pool |
| Background jobs | enqueued vs completed by outcome; job duration p95 |

## Alerts

`ops/prometheus/alerts.yml`, checked with `promtool`. Every rule is something a person should
act on:

| Alert | Fires when |
|---|---|
| `SnipVaultApiDown` / `SnipVaultWorkerDown` | a process can't be scraped (2 min / 5 min) |
| `SnipVaultHighErrorRate` | more than 5% of requests are 5xx for 5 min |
| `SnipVaultSlowRequests` | p95 latency above 500 ms for 10 min |
| `SnipVaultRefreshTokenReuse` | any refresh-token replay (likely theft) |
| `SnipVaultLoginFailureSpike` | more than 1 failed login/s for 10 min |
| `SnipVaultRedisErrors` | Redis failing for 5 min (degraded mode) |
| `SnipVaultJobFailures` | a background job failed |
| `SnipVaultDbPoolExhausted` | the API runs on overflow connections for 10 min |

Thresholds are starting points, to be tuned against real traffic. Delivering alerts
(Alertmanager to email, Slack, or a pager) is deployment configuration, not part of this repo.

## Following one request through the system

Every log line during a request carries its `request_id` (and `user_id` once authenticated),
and the response has the same ID in `X-Request-ID`. When a request enqueues a job, the ID
travels in the Celery message header, and the worker binds it too, with `task` and `task_id`:

```json
{"event": "request", "route": "/v1/exports", "status": 202, "request_id": "9f2c...", "user_id": "..."}
{"event": "export_built", "snippets": 2, "task": "snipvault.export_snippets", "task_id": "...", "request_id": "9f2c..."}
```

So one search for `request_id` returns the API request and the background job it started.
A test checks this end to end with a real worker.

## Worker metrics and the thread pool

The worker is a separate process, so it serves its own metrics (port 9101, `0` disables).
That needs **one process per worker container**: run Celery with `--pool=threads` (or `solo`),
not the default `prefork`, whose forked children would each hold separate counters. Tasks are
I/O-bound (each runs an async database job), so threads suit them.
