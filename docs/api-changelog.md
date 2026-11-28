# API Changelog

Changes to the public HTTP API, newest first.

## Unreleased

### Added
- `GET /v1/health`: liveness check. Returns `{"status": "ok"}` with `200`. No authentication.
