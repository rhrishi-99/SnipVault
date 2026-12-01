# SnipVault — Project Description

A self-hosted code snippet manager with a REST API. Users store code snippets, tag them,
share them publicly or through expiring links, and find them through filtering and
autocomplete.

The point of the project is the engineering, not the product: a production-shaped backend
with a real database, caching, background jobs, rate limiting, observability, CI, and
deployment config. The product surface is kept small on purpose so each of those can be done
properly.

---

## Features

### Users and auth
- Register with email + password; log in to get an **access token** (JWT, 15 min) and a
  **refresh token** (JWT, 7 days).
- Refresh tokens are **rotated**: each use returns a new pair and revokes the old one. Their
  IDs are stored, so logout and reuse detection work. Reusing a revoked refresh token revokes
  every refresh token for that user.
- Passwords hashed with argon2id. Length 12–128 characters, no composition rules (NIST SP
  800-63B).
- Wrong password and unknown email are indistinguishable (same response, same timing).

### Snippets
- Fields: title, description (optional), code, language, tags, visibility, view count,
  created/updated timestamps.
- Visibility is `private` (owner only) or `public` (anyone, no login needed).
- Owners create, read, update, and delete their own snippets.
- Viewing a snippet through `GET /v1/snippets/{id}` increments its view count atomically.
- Listing supports filtering by tag and by language, newest first, with **cursor-based
  pagination**.

### Discovery
- **Public feed**: all public snippets, newest first, paginated.
- **Autocomplete**: `GET /v1/search/suggest?q=` returns titles and tags of public snippets that
  start with the given prefix, served from an in-memory **trie**.

### Share links
- An owner can create an expiring link for any of their snippets, including private ones
  (1 hour to 7 days).
- Anyone with the link can read the snippet until it expires or is revoked.
- Only a hash of the link token is stored; the raw token is shown once, at creation.

### Export
- `POST /v1/exports` starts a background job that bundles all of the user's snippets as JSON
  and returns a job ID immediately.
- `GET /v1/exports/{job_id}` reports the status and returns the result when ready. Results are
  kept for 1 hour.

---

## Limits

| What | Limit |
|---|---|
| Title | 1–200 characters |
| Description | ≤ 2,000 characters |
| Code | ≤ 100 KB |
| Language | lowercase identifier, ≤ 32 characters (e.g. `python`, `go`) |
| Tags per snippet | ≤ 10; each lowercase, 1–32 characters, `[a-z0-9-]` |
| Page size | default 20, max 100 |
| Share link lifetime | 1 hour – 7 days |

---

## Data model

```
users           id (uuid), email (unique, lowercased), password_hash, created_at
snippets        id (uuid), owner_id -> users, title, description, code, language,
                visibility (private|public), views, created_at, updated_at
tags            id, name (unique)
snippet_tags    snippet_id -> snippets, tag_id -> tags            (primary key: both)
share_links     id (uuid), snippet_id -> snippets, token_hash (unique), expires_at,
                revoked_at, created_at
refresh_tokens  jti (uuid), user_id -> users, expires_at, revoked_at, created_at
```

Deleting a user deletes their snippets; deleting a snippet deletes its tags links and share
links. Pagination cursors encode `(created_at, id)` so ordering is stable even when two rows
share a timestamp.

---

## Architecture decisions

- **Caching (two tiers)**: snippet reads go through an in-process **LRU cache** (small, short
  TTL) in front of **Redis** (shared across instances), in front of Postgres. Entries are
  validated against the row's `updated_at` (returned by the view-count UPDATE), so a stale
  copy is never served, even across processes. Writes also invalidate both tiers. View counts
  always hit the database. All snippets are cached, since visibility is checked in Postgres
  before the cache is consulted. See `docs/caching.md`.
- **Rate limiting**: **token bucket** per client (user ID when logged in, IP otherwise). The
  algorithm lives in `app/ds/`; buckets are kept per API process. Known trade-off: with N
  replicas, the effective limit is N× the configured one. A Redis-backed limiter is a possible
  follow-up. `GET /v1/health` is exempt.
- **Autocomplete index**: each API process holds its own tries, built on first use. Writes to
  public snippets bump a version number in Redis; a process rebuilds when it sees the version
  change (checked at most every few seconds), or every 60 s if Redis is unreachable. Matches
  the start of whole titles and tags.
- **Background jobs** (Celery, Redis as broker): exports on demand; Celery Beat purges expired
  share links hourly and expired refresh tokens daily.
- **Data structures** (`trie`, `lru`, `token_bucket`) are written by hand in pure Python, with
  100% test coverage and stated complexity, as a showcase of fundamentals.

---

## Milestones

Each milestone is one PR.

| # | Milestone | Delivers |
|---|---|---|
| 0 | Tooling | uv, Ruff, mypy, pytest, package skeleton |
| 1 | Health | App factory, `/v1` router, `GET /v1/health` |
| 2 | Core | Settings (pydantic-settings), structlog + request-ID middleware, RFC 7807 errors, metrics registry + `/metrics` |
| 3 | Database | docker-compose (Postgres, Redis), async SQLAlchemy, Alembic, all tables |
| 4a | Rate limiting | Token bucket (`app/ds`), per-client limiter dependency, limits on `/metrics` |
| 4b | Auth | Register, login, refresh with rotation, logout, `GET /v1/users/me`; every unauthenticated endpoint rate-limited |
| 5 | Snippets | CRUD, tags, public feed, filters, cursor pagination, view counts |
| 6 | Data structures | Trie and LRU cache, with Hypothesis property tests |
| 7 | Caching + limits | Per-user limits on authenticated endpoints, two-tier cache, autocomplete endpoint |
| 8 | Background jobs | Celery + Beat, share links, export jobs, purge tasks |
| 9 | Observability | Request/cache/job metrics, Grafana dashboard, `docs/metrics.md` |
| 10 | Shipping | Dockerfile, full-stack docker-compose, GitHub Actions CI, nginx config |
| 11 | Infra + release | kustomize manifests, Terraform for AWS (validated, not applied), README, CHANGELOG, `v1.0.0` |

All milestones are complete as of `v1.0.0`.

Milestone 4 was split so that no unauthenticated endpoint ever exists on `main` without a
rate limit: the token bucket moved forward from milestone 6.

---

## Non-goals

- **No ML** of any kind (no language detection, embeddings, or LLM features).
- No web UI; the API and its OpenAPI docs are the interface.
- No organizations, teams, or roles beyond "owner".
- No comments, likes, or forks.
- No full-text search over code; discovery is filters + prefix autocomplete.
- Infrastructure is not deployed to a real AWS account.
