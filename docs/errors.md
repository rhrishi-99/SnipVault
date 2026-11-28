# Errors, logging, and request IDs

## Error responses (RFC 7807)

Every error the API returns, from a missing route to an unexpected crash, has
`Content-Type: application/problem+json` and this shape:

```json
{
  "type": "about:blank",
  "title": "Conflict",
  "status": 409,
  "detail": "Email already registered",
  "request_id": "3e101228e465445c94facd9e2468bc74"
}
```

| Source | Status | Produced by |
|---|---|---|
| Service raises `NotFoundError`, `ConflictError`, `PermissionDeniedError`, `AuthenticationError` | 404, 409, 403, 401 | `AppError` handler |
| FastAPI/Starlette `HTTPException` (unknown route, wrong method) | its status | HTTP error handler |
| Request fails validation | 422, plus an `errors` list | validation handler |
| Anything else escapes | 500 with a generic `detail` | `RequestContextMiddleware` |

Rules:
- **Services raise `AppError` subclasses** (from `app/core/errors.py`); they never build HTTP
  responses. The handlers translate them.
- **Validation errors never echo the submitted input**, only where and why it failed, so
  passwords or code can't leak back into responses.
- **500s never include exception text.** The full traceback goes to the log, tied to the same
  `request_id` the client receives.

## Request IDs and logging

`RequestContextMiddleware` (`app/core/middleware.py`) is the outermost layer. For each request
it:

1. Takes a safe incoming `X-Request-ID` (e.g. from nginx), or generates one.
2. Binds it with `structlog.contextvars`, so **every log line during that request includes
   `request_id` automatically**.
3. Returns it in the `X-Request-ID` response header and in every problem body.
4. Writes one access-log line (`event: "request"`, with method, route template, status,
   duration) and records request metrics.

Logs are JSON lines when `SNIPVAULT_LOG_JSON=true` (the default, for production) and colored
console output otherwise. Run uvicorn with `--no-access-log`; the middleware writes the access
log itself.

## Configuration

All settings come from `SNIPVAULT_`-prefixed environment variables or a `.env` file; see
`.env.example`. `create_app(settings)` takes explicit settings, which is how tests run without
reading the developer's `.env`.
