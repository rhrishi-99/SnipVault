# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.0.0] - 2026-12-01

The first release: every milestone in `project_description.md` is complete.

### Added
- Kubernetes manifests (kustomize base + production overlay): API with autoscaling and a
  disruption budget, Celery worker and Beat, a migrations Job with `wait-for-migrations` init
  containers, ingress routing only public paths, network policies, and pods that pass the
  `restricted` Pod Security level (non-root, read-only root filesystem, no capabilities).
- Terraform for AWS (validated, not applied): VPC across three AZs, EKS with network policy
  enforcement, multi-AZ RDS Postgres 16 with forced TLS, ElastiCache Redis 7 with TLS and
  auth, ECR, and the app's secrets in Secrets Manager.
- CI validates the manifests (kustomize + kubeconform) and the Terraform (`fmt`, `validate`).
- Tests that keep the deploy config in step with the app: ConfigMap keys are real settings,
  the Terraform secret provides exactly the required ones, and versions agree.
- Production Docker image (multi-stage, uv, non-root, health check) and a full-stack
  docker compose: migrate, API, worker, Beat, and nginx in front.
- nginx reverse proxy: unspoofable client IPs for rate limits, request IDs, hidden
  `/metrics`, body-size cap, hardening headers.
- GitHub Actions CI: lint, types, tests with coverage gates, config validation, and a
  full-stack smoke test (`tests/smoke/stack_smoke.py`).
- Observability: SQL timing and connection-pool metrics; job metrics served by the worker on
  its own port; request IDs carried into background jobs' logs; a Grafana dashboard generated
  from code; Prometheus alert rules; Prometheus and Grafana in docker-compose (opt-in profile).
- Background jobs with Celery (Redis broker): export jobs (`POST /v1/exports`, poll for the
  result) and Beat-scheduled purges of expired share links and refresh tokens.
- Share links: expiring, revocable links to a snippet (private ones included); only the
  token's SHA-256 is stored.
- Two-tier snippet cache (in-process LRU, then Redis) validated by `updated_at`, so it never
  serves stale content, even across processes; degrades to Postgres when Redis is down.
- Autocomplete `GET /v1/search/suggest` over public titles and tags, served from in-memory
  tries kept fresh across processes via a Redis version counter.
- Per-user rate limits on authenticated endpoints.
- Cache, Redis-error, and search-index metrics.
- Hand-written trie (`app/ds/trie.py`, a full `MutableMapping` with lazy sorted prefix
  queries) and LRU cache with TTL (`app/ds/lru.py`, O(1) operations), with stateful property
  tests against reference models and 100% coverage.
- Snippets API: create, read (atomic view counting), partial update, delete, list your own
  (filter by tag and language), and a public feed, with cursor pagination and shared tags.
- Optional authentication for endpoints that also serve anonymous callers.
- Accounts and authentication: register, login, refresh with rotation and reuse detection,
  logout, `GET /v1/users/me`. argon2id passwords (auto-upgraded on login), HS256 JWTs with a
  checked token type, timing-equalized login failures, rate limits on every auth endpoint.
- `snipvault_auth_events_total` metric.
- Hand-written token bucket and keyed rate limiter (`app/ds/token_bucket.py`), with Hypothesis
  property tests and 100% coverage.
- Rate-limiting dependency returning `429` with `Retry-After`; applied to `GET /metrics`.
- PostgreSQL schema (users, snippets, tags, share links, refresh tokens) with async SQLAlchemy,
  CHECK constraints for every spec limit, and indexes for each planned query.
- Alembic migrations (async), with tests that fail on model/migration drift and round-trip
  every migration.
- `docker-compose.yml` with Postgres 16 and Redis 7 for local development.
- Integration tests against a real Postgres via testcontainers.
- Settings from `SNIPVAULT_*` environment variables (pydantic-settings), with `.env.example`.
- Structured logging with structlog: JSON in production, console locally; every log line
  carries the request ID.
- Request middleware: `X-Request-ID` handling, one access-log line per request, request
  metrics, and a safe 500 for unhandled exceptions.
- RFC 7807 problem responses for every error, with `AppError` types for services to raise.
- Prometheus metrics endpoint `GET /metrics` with request count and latency.
- `GET /v1/health` liveness endpoint and the FastAPI application factory.
- Project tooling: uv, Ruff, mypy (strict), pytest with coverage.
- Project description: spec, data model, and milestone plan.

### Fixed
- Viewing a snippet changed its `updated_at`: the model's `onupdate` also fired for the view
  counter's UPDATE.

### Changed
- The version (`1.0.0`) has one source in code, `app.__version__`, which the API reports.
- Production runs one uvicorn process per container instead of gunicorn workers.
- Worker logs are written as plain JSON lines (Celery no longer re-wraps stdout).
- Line endings are normalized to LF (`.gitattributes`).
- Row timestamps default to `clock_timestamp()` instead of `now()` (new migration), so rows
  inserted in one transaction still get distinct, ordered `created_at` values.
- The migration drift check also compares column defaults.
- The server starts with `uvicorn app.main:create_app --factory`; there is no module-level
  app.
- `SNIPVAULT_DATABASE_URL` is required.

[Unreleased]: https://github.com/rhrishi-99/SnipVault/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/rhrishi-99/SnipVault/releases/tag/v1.0.0
