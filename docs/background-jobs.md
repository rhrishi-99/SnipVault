# Background jobs, exports, and share links

## Processes

| Process | Command | Does |
|---|---|---|
| API | `uv run uvicorn app.main:create_app --factory` | Serves HTTP; **enqueues** jobs |
| Worker | `uv run celery -A app.workers worker --pool=threads --loglevel=info` | **Runs** jobs (threads pool: one process, one metrics endpoint; see observability.md) |
| Beat | `uv run celery -A app.workers beat --loglevel=info` | **Schedules** recurring jobs |

Redis is the broker (job queue) and the result store. Run exactly one Beat process; any
number of workers.

## How the code is split

- `app/core/celery.py`: the Celery **factory** (`create_celery`), task names, Beat schedule, and
  `JobQueue`, the API's typed handle for enqueueing by name and reading job state.
- `app/workers/tasks.py`: `register_tasks(celery, settings)` attaches the tasks to an app.
  Tests use it to build a worker with test settings.
- `app/workers/celery.py`: the CLI entrypoint (`-A app.workers` finds it). It's the only
  module that builds an app from the environment at import time; the API never imports it.

Tasks are thin synchronous wrappers: each runs `asyncio.run()` on an async service function
with a fresh `NullPool` engine (asyncpg connections can't outlive the event loop that opened
them, and every `asyncio.run` starts a new one). Business logic stays in `app/services/`.

Celery's type stubs can't name the app class without `Any`, so Celery's types are confined to
`app/core/celery.py` and `app/workers/tasks.py` (the only two modules with a mypy exception);
everything else goes through `JobQueue`.

## Reliability

| Setting | Why |
|---|---|
| `task_acks_late` + `task_reject_on_worker_lost` | A task is acknowledged after it finishes; if a worker dies mid-task, the broker redelivers it. So every task is safe to run twice: exports are read-only, purges are idempotent. |
| `worker_prefetch_multiplier=1` | A worker reserves one task at a time, so a long export doesn't hold others hostage. |
| No publish retries; 0.5 s socket timeouts; result-backend `retry_policy` of 0 retries | If Redis is down, `POST /v1/exports` and status checks answer **503 promptly**. Without the last setting, Celery's Redis result backend retries 20 times, a second apart, and a status check would hang ~20 s then fail with a 500 (found by a test). |
| `shared=False` on every task | Celery's default registers each task in *every* app in the process, so a second app silently keeps the first one's tasks. |

## Exports

```
POST /v1/exports                → 202 {job_id, status_url}     (Location: status_url)
GET  /v1/exports/{job_id}       → {job_id, status, result}
```

`status` is `pending`, `running`, `succeeded`, or `failed`; `result` (all your snippets,
oldest first, with code and tags) is present once `succeeded` and kept for 1 hour.

- The API **never waits** for a job: it enqueues and returns at once, and clients poll.
- **Jobs are private.** Before enqueueing, the API records "job → owner" in Redis; a status
  request from anyone else gets the same `404` as an unknown job, so job IDs can't be probed.
- Rate limit: 5 exports per hour per user.

## Share links

```
POST   /v1/snippets/{id}/share-links            {ttl_hours: 1..168}  → 201 {..., token, url}
GET    /v1/snippets/{id}/share-links                                 → links (no tokens)
DELETE /v1/snippets/{id}/share-links/{link_id}                       → 204 (revoke; idempotent)
GET    /v1/shared/{token}                       (no login)           → the snippet; counts a view
```

- A link grants read access to one snippet, **private ones included**, to anyone holding it.
- The token is 256 random bits (`secrets.token_urlsafe(32)`). **Only its SHA-256 is stored**;
  the raw token appears once, in the creation response. A plain hash is enough because the
  token is random and long: unlike a password, there's nothing to brute-force.
- Expired, revoked, and unknown tokens all get the same `404`.
- Viewing through a link uses the same atomic view count and version-checked cache as a normal
  view (`count_view` in `app/services/snippets.py`).

## Scheduled jobs (Beat)

| Task | When | Deletes |
|---|---|---|
| `snipvault.purge_expired_share_links` | hourly | links that expired or were revoked |
| `snipvault.purge_expired_refresh_tokens` | daily, 03:30 UTC | refresh tokens past expiry; revoked-but-unexpired ones are **kept**, since reuse detection needs them |

## Tests

`tests/integration/test_exports.py` starts a **real Celery worker** in a background thread
(`celery.contrib.testing.worker.start_worker`, solo pool) against the test Redis and Postgres,
then drives exports through the API and runs the purge tasks through the worker. Because the
worker has its own database connections, these tests commit their data and clean up after.
