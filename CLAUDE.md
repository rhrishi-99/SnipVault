# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

---

## Project

**SnipVault** — a self-hosted code snippet manager. Backend-first portfolio project. See `project_description.md` for the full spec, milestones, and non-goals. If a request conflicts with `project_description.md`, flag it before proceeding.

**Positioning matters.** This project exists to demonstrate *software engineering* skills — REST APIs, databases, caching, concurrency, deployment, observability. It is deliberately not an ML project. Do not suggest ML features (language classifiers, semantic search embeddings, LLM-powered anything) even if they'd be technically interesting. If the user asks for one, push back once and confirm before implementing.

---

## Stack

- **Language**: Python 3.12
- **Web framework**: FastAPI (async)
- **ORM**: SQLAlchemy 2.x (async, `select()` style — no legacy `Query`)
- **Migrations**: Alembic
- **DB**: PostgreSQL 16, via the `asyncpg` driver (URLs are `postgresql+asyncpg://...`)
- **Cache / broker**: Redis 7
- **Background jobs**: Celery + Celery Beat
- **Server**: uvicorn, one process per container in production (scale with replicas, not gunicorn workers: caches, rate limits, and metrics are per process; see `docs/deployment.md`)
- **Auth**: PyJWT (tokens), argon2-cffi (password hashing)
- **Config**: pydantic-settings
- **Tests**: pytest, pytest-asyncio, pytest-cov, testcontainers-python, Hypothesis (property-based), httpx (async API client), locust (load)
- **Lint / format**: Ruff (both linter and formatter — no Black)
- **Typecheck**: mypy in strict mode on `app/`
- **Container**: Docker, docker-compose for local
- **Infra**: Terraform for AWS, kustomize for k8s manifests
- **Observability**: prometheus-client, structlog, Grafana

Package management: **uv**. Use `uv add` / `uv sync`, not `pip install`.

---

## Repository Layout

```
app/
├── api/         # FastAPI routers — thin, delegate to services
├── core/        # config, security, logging, middleware
├── db/          # SQLAlchemy models, session, Alembic env + migration versions
├── services/    # business logic — all DB access flows through here
├── ds/          # hand-rolled data structures (trie, lru, token_bucket)
├── workers/     # Celery tasks
└── main.py      # app factory + router registration
tests/{unit,integration,load}/
infra/{terraform,k8s,nginx}/
ops/grafana/
docs/
```

**Layering rule:** `api → services → db`. Routers never touch SQLAlchemy directly. Services never import from `api/`. `ds/` is pure — no framework imports, no I/O.

---

## Conventions

### Python style
- Ruff config in `pyproject.toml`. Do not disable rules inline unless the reason is written in a comment on the same line.
- Type hints on every function signature. `mypy --strict` must pass.
- No `Any` in `app/` code. Use `object` or a `TypedDict` / `Protocol` instead. `Any` is allowed in tests.
- Prefer `from __future__ import annotations` at the top of every module.
- No wildcard imports.
- Docstrings on public functions in `services/` and `ds/`. Google style. Skip docstrings on obvious CRUD methods in routers.

### Async
- Everything in `api/` and `services/` is `async`. Blocking calls (CPU work, sync libs) go through `asyncio.to_thread` or into a Celery task.
- Never mix sync and async SQLAlchemy sessions. All app code uses `AsyncSession`.
- Do not call `.get()` or `.wait()` on a Celery `AsyncResult` from request handlers — enqueue and return a job ID.
- The API enqueues by task name through `JobQueue` (`app/core/celery.py`) and never imports `app.workers`. Tasks are registered in `register_tasks()` (`app/workers/tasks.py`) with `shared=False`; the CLI entrypoint is `app/workers/celery.py`. Celery's types stay inside those two modules (see the mypy override in `pyproject.toml`).
- Tasks run with `task_acks_late`, so a task may run twice after a worker crash: keep every task idempotent.
- Celery tasks are sync functions. A task is a thin wrapper that calls `asyncio.run()` on an async service function, so business logic stays in `services/` and still uses `AsyncSession`. Workers create their async engine with `poolclass=NullPool`: pooled async connections are bound to the event loop that created them, and each `asyncio.run()` starts a new loop.

### Database
- All schema changes go through Alembic. Never edit a migration that has been merged to `main`; write a new one. A migration still on an unmerged branch may be regenerated.
- Every migration must be reversible (`downgrade()` implemented) unless it's a data-only migration explicitly marked non-reversible in the message.
- No raw SQL in `services/`. Use SQLAlchemy `select()` / `insert()` / `update()`. Exception: the view-count increment uses `UPDATE ... SET views = views + 1` via `sqlalchemy.update()` — this is intentional, do not "fix" it to a SELECT-then-UPDATE.
- Cursor-based pagination only. Never offset-based.
- Indexes for every new query pattern. If adding a query, add its supporting index in the same PR.

### API
- All request/response models are Pydantic v2, defined in `app/api/schemas/`.
- Errors follow RFC 7807 (`application/problem+json`). Use the `problem_response()` helper in `app/core/errors.py`.
- Every route has an OpenAPI `summary` and `response_model`.
- Version prefix is `/v1`. Do not introduce `/v2` without discussion.
- New endpoints require: router entry, Pydantic schemas, service function, at least one integration test, and an entry in `docs/api-changelog.md`.

### Auth
- JWT with short-lived access token (15 min) + refresh token (7 days).
- Passwords hashed with `argon2-cffi`. Never bcrypt, never plain SHA.
- Secrets loaded from env via `pydantic-settings`. Never hardcoded, never logged.
- The `get_current_user` dependency is the only path to reading the authed user. Do not decode JWTs elsewhere. For endpoints that also serve anonymous callers, use `OptionalUser` (`get_optional_user`), which delegates to `get_current_user` whenever a token is sent.

### Data structures (`app/ds/`)
- Pure Python, no external deps beyond stdlib.
- 100% unit test coverage. Property-based tests with Hypothesis where it fits (trie, LRU).
- Include a docstring section `Complexity:` stating time and space for each public method.
- These are showpieces. Code quality bar is higher here than elsewhere.

### Testing
- Coverage gate: **85% overall, 100% on `app/ds/`**. Do not lower these to make a PR pass.
- Unit tests are fast (< 100ms each) and hit no I/O. Exception: Hypothesis property and stateful tests in `tests/unit/ds/`, which run hundreds of generated cases; keep each under ~3 s by tuning `max_examples`, never by dropping cases that probe edge conditions.
- The stateful tests in `tests/unit/ds/` compare each structure against a simple reference model. When changing a data structure, check that an injected bug still makes them fail (see `docs/data-structures.md`).
- Integration tests use testcontainers or `docker-compose.test.yml`. Never mock the DB in integration tests.
- Every bug fix starts with a failing test that reproduces the bug.
- Don't test framework internals. Don't test Pydantic validation of trivial fields.

### Logging
- `structlog` configured in `app/core/logging.py`. Use `log = structlog.get_logger(__name__)`.
- No `print()`. No bare `logging.info(...)`.
- Every log line in a request context includes `request_id` and `user_id` (if authed) automatically via middleware — don't pass them manually.
- Log levels: `debug` for tracing, `info` for state changes, `warning` for degraded behavior, `error` for handled failures, `critical` reserved for "wake someone up."
- Never log secrets, tokens, passwords, or full request bodies.

### Metrics
- Use the `prometheus_client` registry in `app/core/metrics.py`. Do not create parallel registries.
- New metrics need a name following `snipvault_<subsystem>_<what>_<unit>`. Document in `docs/metrics.md` (a test enforces it).
- The Grafana dashboard is generated by `ops/grafana/dashboard.py`; never hand-edit `ops/grafana/dashboards/snipvault.json`. Regenerate it after changing the script (a test checks they match and that every queried metric exists).

---

## Commit & PR Discipline

- **Conventional Commits.** Types: `feat`, `fix`, `refactor`, `perf`, `test`, `docs`, `chore`, `ci`, `build`. Scope in parens: `feat(snippets): add tag filtering`.
- Commits are small and self-contained. If a commit touches more than ~200 lines outside of generated files or migrations, it should probably be split.
- PRs target `main`. Every PR gets a description with: **what changed**, **why**, **how tested**. Even solo PRs.
- CI must be green before merge: Ruff, mypy, pytest, coverage ≥ 85% overall and 100% on `app/ds/`, config validation, Docker build + full-stack smoke test (`.github/workflows/ci.yml`).
- Squash-merge PRs. Keep `main` linear.
- Tag releases as `vX.Y.Z` with a changelog entry in `CHANGELOG.md` (Keep a Changelog format).

---

## Working With Claude Code

### Before writing code
1. Read `project_description.md` for the milestone context.
2. Check `docs/` for an ADR or design note on the area you're touching.
3. If the change spans more than one module, sketch the plan in the PR description before writing code.

### When adding a feature
- Start with the schema (Pydantic + SQLAlchemy + migration).
- Then the service function with unit tests.
- Then the router and integration test.
- Then docs + changelog.
- One PR per milestone item where feasible.

### When fixing a bug
- Write the failing test first. Commit it. Then fix.
- If the bug reveals a missing invariant, add it as an assertion or a schema constraint, not just a patch.

### When you're not sure
- Ask. Don't guess about business rules, auth policy, or data model changes.
- For style/naming ambiguities, follow the closest existing example in the same layer.
- If a task seems to require ML, an external SaaS, or a new top-level dependency, stop and confirm.

### What not to do
- Don't add dependencies casually. Every new dep needs a one-line justification in the PR description.
- Don't refactor unrelated code in a feature PR. Open a separate `refactor:` PR.
- Don't disable tests, lints, or type checks to unblock a merge. Fix the underlying issue or flag it.
- Don't introduce global state. Use FastAPI dependencies.
- Don't add `# type: ignore` without a reason comment.
- Don't write "TODO" without an issue link or a `# TODO(#123):` reference.

---

## Common Commands

```bash
# Setup
uv sync                              # install deps
cp .env.example .env                 # local settings (gitignored); includes SNIPVAULT_DATABASE_URL
docker compose up -d db redis        # start deps only (Postgres on host port 5433, see below)
uv run alembic upgrade head          # apply migrations

# Dev loop
uv run uvicorn app.main:create_app --factory --reload --no-access-log   # no module-level app; middleware writes the access log
uv run celery -A app.workers worker --loglevel=info --pool=threads   # threads (or solo), never prefork: see docs/observability.md
uv run celery -A app.workers beat --loglevel=info

# Quality gates (all must pass before PR)
uv run ruff check .
uv run ruff format --check .
uv run mypy app
uv run pytest --cov=app --cov-fail-under=85
uv run pytest tests/unit --cov=app/ds --cov-fail-under=100   # ds/ gate; the line above doesn't enforce it

# Running a subset of tests
uv run pytest tests/unit                                    # fast, no Docker needed
uv run pytest tests/integration                             # needs Docker running (testcontainers)
uv run pytest tests/unit/test_trie.py::test_prefix_search   # single test (example path)
uv run pytest -k lru -x                                     # match by name, stop at first failure

# Migrations
uv run alembic revision --autogenerate -m "add share_links"
uv run alembic downgrade -1

# Full stack local (needs SNIPVAULT_JWT_SECRET in .env): http://localhost:8080 through nginx
docker compose up --build
uv run python tests/smoke/stack_smoke.py          # end-to-end check against it (CI runs this too)

# Load test
uv run locust -f tests/load/locustfile.py --host http://localhost:8000

# Infra validation (Docker only; no cluster or AWS account). CI runs the same, pinned images.
docker run --rm -v "$PWD/infra/k8s:/k8s:ro" registry.k8s.io/kustomize/kustomize:v5.4.3 build /k8s/overlays/production \
  | docker run -i --rm ghcr.io/yannh/kubeconform:v0.6.7 -strict -summary -kubernetes-version 1.33.0 -
docker run --rm -v "$PWD/infra/terraform:/tf" -w /tf hashicorp/terraform:1.10.5 init -backend=false   # then: validate
```

**Infra is validated, never applied.** Don't run `terraform plan`/`apply` or `kubectl apply` against a real account or a cluster you didn't create for the task (`project_description.md` non-goals). Commit `.terraform.lock.hcl`; never commit `*.tfvars`, `backend.hcl`, or state. In Git Bash, set `MSYS_NO_PATHCONV=1` for `docker run -v` commands.

**Deploy config is tested against the app** (`tests/unit/test_deploy_config.py`): a new setting with no default must also be added to the Terraform secret in `infra/terraform/app.tf`; a ConfigMap key must be a real setting. A release bumps the version in `pyproject.toml`, `app/__init__.py`, and the k8s `newTag`s together.

The `uv run` commands above are the reference. `make` isn't installed on Windows by default, so if a `Makefile` is added, treat it as a shortcut, not the only way to run something.

**Ports:** compose maps Postgres to host port **5433** (not 5432) so it can't collide with a locally installed Postgres. Override with `SNIPVAULT_DB_HOST_PORT` / `SNIPVAULT_REDIS_HOST_PORT`.

**Migrations:** after changing `app/db/models.py`, run `alembic revision --autogenerate`, then *read the generated file* before committing. Autogenerate misses some changes (e.g. renames look like drop + add). `tests/integration/test_database.py` fails if models and migrations drift, and round-trips every migration (downgrade to base, upgrade to head).

**On Windows:**
- Celery's default `prefork` pool doesn't work on Windows, and the project doesn't use it anywhere: workers run `--pool=threads` (or `solo`) so each worker is one process with one metrics endpoint.

---

## Security Notes

- `.env` is gitignored. Commit `.env.example` with dummy values.
- Never commit secrets. If one leaks, rotate immediately and rewrite history.
- Redis holds only derived data (caches, counters). Every Redis call goes through `tolerate_redis_errors` (`app/core/redis.py`) so an outage degrades the app instead of failing requests; never make Redis the source of truth for anything.
- Authenticated endpoints use `user_rate_limit` (per user); unauthenticated ones use `rate_limit` (per IP).
- Rate limits are load-bearing, not decorative. Do not add unauthenticated endpoints without a rate limit. Only exception: `GET /v1/health`, which infrastructure probes (k8s, load balancers) poll every few seconds and must never be throttled.
- SQL injection: SQLAlchemy parameterization protects us — never build queries by string concatenation.
- CORS is off by default. Enable per-route only if needed.
- Only nginx is published in the stack. It overwrites `X-Forwarded-For` (so clients can't choose their rate-limit key) and hides `/metrics`. Never publish the API port directly while `FORWARDED_ALLOW_IPS=*`.
- The image runs as UID 10001 and contains no `.env` (`.dockerignore`); keep it that way.

---

## Documentation Expectations

Every merged milestone updates:
- `README.md` — quickstart, feature list, architecture diagram link.
- `CHANGELOG.md` — what changed.
- `docs/` — any new subsystem gets a short doc (goal: one page, not a book).

The README is the recruiter-facing surface. Keep it tight, with a clear "what this project demonstrates" section near the top.
