# API Changelog

Changes to the public HTTP API, newest first.

## Unreleased

### Added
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
