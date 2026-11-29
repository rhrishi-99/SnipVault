# SnipVault

[![CI](https://github.com/rhrishi-99/SnipVault/actions/workflows/ci.yml/badge.svg)](https://github.com/rhrishi-99/SnipVault/actions/workflows/ci.yml)

A self-hosted code snippet manager with a REST API, built as a production-shaped Python
backend.

> **Status:** in development. Done so far: app skeleton, health check, configuration,
> structured logging, RFC 7807 errors, Prometheus metrics, the PostgreSQL schema with
> migrations, rate limiting, authentication, and the snippets API. See the
> [milestone plan](project_description.md#milestones).

## What this project demonstrates

- **API design**: versioned REST API (`/v1`) on FastAPI, with consistent RFC 7807 errors
- **Security**: argon2id passwords, short-lived JWT access tokens, rotating refresh tokens
  with theft detection, logins that don't reveal which emails exist (same response, same
  timing), rate limits on every unauthenticated endpoint
- **Algorithms and data structures**: hand-written token bucket, trie, and LRU cache (O(1)
  doubly-linked list + hash map, with TTL), each with documented complexity and 100% coverage.
  Verified by stateful property tests against reference models (Hypothesis), which found a
  floating-point edge case; the tests are themselves checked by injecting bugs
- **Data modelling**: PostgreSQL with constraints that enforce every business limit, indexes
  matched to each query, reversible Alembic migrations tested in CI
- **Observability**: structured JSON logs with request IDs that follow a request into its
  background jobs, Prometheus metrics (HTTP, cache, auth, SQL, pool, jobs), a Grafana dashboard
  generated from code, and alert rules; tests keep dashboard and alerts in sync with the code
- **Concurrency-safe data access**: atomic view counters (`views = views + 1`, verified with
  25 simultaneous requests), race-free tag creation (`ON CONFLICT DO NOTHING`), keyset
  pagination that stays fast and consistent at any depth
- **Testing**: integration tests against a real Postgres (testcontainers), never a mock;
  query-plan tests that check the intended indexes are usable
- **Code quality**: strict typing (mypy `--strict`, no `Any`), Ruff, high test coverage
- **Caching that can't serve stale data**: in-process LRU + Redis, validated against the row's
  version on every read; the app keeps working when Redis is down (tested)
- **Background jobs**: Celery exports (enqueue, return a job ID, poll), Beat-scheduled
  clean-up, idempotent tasks with late acks; tested end to end with a real worker
- **Shipping**: multi-stage non-root Docker image, full-stack docker compose behind nginx,
  and GitHub Actions CI that ends by booting the whole stack and smoke-testing it
- **Coming next**:
  Kubernetes, and Terraform

## Quickstart: the whole system in Docker

```bash
cp .env.example .env    # set SNIPVAULT_JWT_SECRET to a random value
docker compose up --build
```

Then open http://localhost:8080/docs. That runs nginx, the API, a Celery worker and Beat,
Postgres, and Redis; add `--profile observability` for Prometheus and Grafana
(http://localhost:3000).

## Developing locally

Requires [uv](https://docs.astral.sh/uv/) (it downloads Python 3.12 itself) and Docker.

```bash
uv sync                                          # install dependencies
cp .env.example .env                             # local settings
docker compose up -d db redis                    # Postgres (host port 5433) and Redis
uv run alembic upgrade head                      # create the schema
uv run uvicorn app.main:create_app --factory --reload --no-access-log
uv run celery -A app.workers worker --loglevel=info --pool=threads   # second terminal; runs exports
docker compose --profile observability up -d prometheus grafana     # optional: dashboard on :3000
```

Then open http://localhost:8000/docs for the interactive API docs, or:

```bash
curl http://localhost:8000/v1/health             # {"status":"ok"}
curl http://localhost:8000/metrics               # Prometheus metrics

# create an account, log in, call an authenticated endpoint
curl -X POST localhost:8000/v1/auth/register -H 'content-type: application/json' \
  -d '{"email": "ada@example.com", "password": "a long passphrase"}'
curl -X POST localhost:8000/v1/auth/login -H 'content-type: application/json' \
  -d '{"email": "ada@example.com", "password": "a long passphrase"}'   # -> access_token
curl localhost:8000/v1/users/me -H "Authorization: Bearer <access_token>"
```

## Development

```bash
uv run ruff check .          # lint
uv run ruff format --check . # formatting
uv run mypy app              # type check
uv run pytest --cov=app      # tests with coverage (integration tests need Docker running)
```

## Docs

- [Project description](project_description.md): features, data model, milestones
- [Database](docs/database.md): tables, constraints, indexes, migrations
- [Authentication](docs/auth.md): tokens, rotation, reuse detection, password handling
- [Snippets](docs/snippets.md): endpoints, visibility rules, pagination, view counting
- [Data structures](docs/data-structures.md): trie, LRU cache, and how they're tested
- [Caching and autocomplete](docs/caching.md): two-tier cache, version validation, Redis outages
- [Background jobs](docs/background-jobs.md): Celery, exports, share links, scheduled purges
- [Observability](docs/observability.md): dashboard, alerts, following a request into its jobs
- [Deployment](docs/deployment.md): image, compose stack, nginx, CI
- [Rate limiting](docs/rate-limiting.md): token bucket, limits, trade-offs
- [Errors, logging, and request IDs](docs/errors.md)
- [Metrics](docs/metrics.md)
- [API changelog](docs/api-changelog.md)
