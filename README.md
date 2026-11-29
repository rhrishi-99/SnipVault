# SnipVault

A self-hosted code snippet manager with a REST API, built as a production-shaped Python
backend.

> **Status:** in development. Done so far: app skeleton, health check, configuration,
> structured logging, RFC 7807 errors, Prometheus metrics, the PostgreSQL schema with
> migrations, and rate limiting. See the [milestone plan](project_description.md#milestones).

## What this project demonstrates

- **API design**: versioned REST API (`/v1`) on FastAPI, with consistent RFC 7807 errors
- **Algorithms**: a hand-written token-bucket rate limiter, verified with property-based tests
  (Hypothesis), which found and pinned down a floating-point edge case
- **Data modelling**: PostgreSQL with constraints that enforce every business limit, indexes
  matched to each query, reversible Alembic migrations tested in CI
- **Observability**: structured JSON logs with request IDs, Prometheus metrics by route
- **Testing**: integration tests against a real Postgres (testcontainers), never a mock
- **Code quality**: strict typing (mypy `--strict`, no `Any`), Ruff, high test coverage
- **Coming next**: JWT auth with refresh-token rotation, Redis caching, Celery jobs,
  a hand-written trie and LRU cache, Docker, CI, Kubernetes, and Terraform

## Quickstart

Requires [uv](https://docs.astral.sh/uv/) (it downloads Python 3.12 itself) and Docker.

```bash
uv sync                                          # install dependencies
cp .env.example .env                             # local settings
docker compose up -d db redis                    # Postgres (host port 5433) and Redis
uv run alembic upgrade head                      # create the schema
uv run uvicorn app.main:create_app --factory --reload --no-access-log
```

Then open http://localhost:8000/docs for the interactive API docs, or:

```bash
curl http://localhost:8000/v1/health             # {"status":"ok"}
curl http://localhost:8000/metrics               # Prometheus metrics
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
- [Rate limiting](docs/rate-limiting.md): token bucket, limits, trade-offs
- [Errors, logging, and request IDs](docs/errors.md)
- [Metrics](docs/metrics.md)
- [API changelog](docs/api-changelog.md)
