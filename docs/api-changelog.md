# API Changelog

Changes to the public HTTP API, newest first.

## Unreleased

### Added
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
