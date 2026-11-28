# SnipVault

A self-hosted code snippet manager with a REST API, built as a production-shaped Python
backend.

> **Status:** in development. Done so far: app skeleton, health check, configuration,
> structured logging, RFC 7807 errors, and Prometheus metrics. See the
> [milestone plan](project_description.md#milestones).

## What this project demonstrates

- **API design**: versioned REST API (`/v1`) on FastAPI, with consistent RFC 7807 errors
- **Observability**: structured JSON logs with request IDs, Prometheus metrics by route
- **Code quality**: strict typing (mypy `--strict`, no `Any`), Ruff, high test coverage
- **Coming next**: PostgreSQL + Alembic, JWT auth with refresh-token rotation, Redis caching,
  Celery jobs, hand-written data structures (trie, LRU, token bucket), Docker, CI, Kubernetes,
  and Terraform

## Quickstart

Requires [uv](https://docs.astral.sh/uv/). It downloads the right Python (3.12) itself.

```bash
uv sync                                          # install dependencies
cp .env.example .env                             # optional: local settings
uv run uvicorn app.main:app --reload --no-access-log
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
uv run pytest --cov=app      # tests with coverage
```

## Docs

- [Project description](project_description.md): features, data model, milestones
- [Errors, logging, and request IDs](docs/errors.md)
- [Metrics](docs/metrics.md)
- [API changelog](docs/api-changelog.md)
