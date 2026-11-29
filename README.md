# SnipVault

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
- **Algorithms**: a hand-written token-bucket rate limiter, verified with property-based tests
  (Hypothesis), which found and pinned down a floating-point edge case
- **Data modelling**: PostgreSQL with constraints that enforce every business limit, indexes
  matched to each query, reversible Alembic migrations tested in CI
- **Observability**: structured JSON logs with request IDs, Prometheus metrics by route
- **Concurrency-safe data access**: atomic view counters (`views = views + 1`, verified with
  25 simultaneous requests), race-free tag creation (`ON CONFLICT DO NOTHING`), keyset
  pagination that stays fast and consistent at any depth
- **Testing**: integration tests against a real Postgres (testcontainers), never a mock;
  query-plan tests that check the intended indexes are usable
- **Code quality**: strict typing (mypy `--strict`, no `Any`), Ruff, high test coverage
- **Coming next**: Redis caching, Celery jobs, a hand-written trie and LRU cache, Docker, CI,
  Kubernetes, and Terraform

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
- [Rate limiting](docs/rate-limiting.md): token bucket, limits, trade-offs
- [Errors, logging, and request IDs](docs/errors.md)
- [Metrics](docs/metrics.md)
- [API changelog](docs/api-changelog.md)
