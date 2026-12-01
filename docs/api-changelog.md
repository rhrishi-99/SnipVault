# API Changelog

Changes to the public HTTP API, newest first.

## 1.0.0 (2026-12-01)

The first release: everything below is the initial API.

### Added
- **Share links**: `POST /v1/snippets/{id}/share-links` `{ttl_hours}` (1–168) → `201` with the
  token (shown once) and `url`; `GET` lists links (no tokens); `DELETE .../{link_id}` revokes.
  `GET /v1/shared/{token}` reads the snippet without logging in (private ones too) and counts
  a view; expired, revoked, and unknown tokens are `404`. Rate limit 60/minute per IP.
- **Exports**: `POST /v1/exports` → `202 {job_id, status_url}` (and `Location`);
  `GET /v1/exports/{job_id}` → `{status, result}` with `status` one of `pending`, `running`,
  `succeeded`, `failed`. Results kept 1 hour; only the owner can read a job. `503` with
  `Retry-After` if the queue is unavailable. Rate limit 5/hour per user.
- `GET /v1/search/suggest?q=&limit=` → `{suggestions: [{text, kind}]}`: public titles and tags
  starting with `q` (case-insensitive), alphabetical. `limit` 1–20 (default 10). Rate limit
  120/minute per IP.
- Authenticated snippet endpoints and `GET /v1/users/me` are rate-limited **per user**: writes
  60/minute, reads 300/minute.

- **Snippets** (see [snippets.md](snippets.md)):
  - `POST /v1/snippets` → `201` snippet. Title trimmed, language and tags lowercased,
    duplicate tags dropped.
  - `GET /v1/snippets` → your snippets, newest first, filterable by `tag` and `language`.
  - `GET /v1/snippets/{id}` → snippet with code; counts a view. Auth optional: anyone can read
    public snippets; private ones are `404` for everyone but the owner.
  - `PATCH /v1/snippets/{id}` → partial update (`tags` replaces the set; `description: null`
    clears it). `403` on someone else's public snippet.
  - `DELETE /v1/snippets/{id}` → `204`.
  - `GET /v1/public/snippets` → public feed, newest first.
  - Lists return `{items, next_cursor}`; items omit `code`. `limit` 1–100 (default 20); a bad
    `cursor` is `400`.
- `POST /v1/auth/register` `{email, password}` → `201` user. Password 12–128 characters;
  email stored lowercase; `409` if taken. Rate limit 10/hour.
- `POST /v1/auth/login` `{email, password}` → `200`
  `{access_token, refresh_token, token_type: "bearer", expires_in}`; `401` for wrong
  credentials (same response for unknown email). Rate limit 5/minute.
- `POST /v1/auth/refresh` `{refresh_token}` → `200` new pair; the old refresh token is revoked.
  Reusing a revoked refresh token returns `401` and revokes all of the user's refresh tokens.
- `POST /v1/auth/logout` `{refresh_token}` → `204`; idempotent.
- `GET /v1/users/me` (bearer access token) → `200` `{id, email, created_at}`.
- `401` responses carry `WWW-Authenticate: Bearer`.
- **Rate limiting**: limited endpoints return `429` (problem body) with a `Retry-After` header
  in whole seconds. Limits are per client IP. `GET /metrics` allows 30 requests per minute;
  `GET /v1/health` is never limited.
- **Error format**: every error response is an RFC 7807 problem
  (`Content-Type: application/problem+json`) with `type`, `title`, `status`, optional
  `detail`, and `request_id`. Validation failures (`422`) add an `errors` list of
  `{loc, msg, type}`. See [errors.md](errors.md).
- **`X-Request-ID`** header on every response. A caller-supplied `X-Request-ID` is reused if
  it is 1–128 characters of `[A-Za-z0-9._-]`; otherwise a new one is generated.
- `GET /metrics`: Prometheus metrics (operations endpoint, outside `/v1`, not in the OpenAPI
  schema).
- `GET /v1/health`: liveness check. Returns `{"status": "ok"}` with `200`. No authentication.

### Fixed
- Viewing a snippet no longer changes its `updated_at`.
