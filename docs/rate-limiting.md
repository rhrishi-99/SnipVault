# Rate limiting

Every unauthenticated endpoint is rate-limited, except `GET /v1/health` (polled by
infrastructure probes). Over the limit, the API answers `429 Too Many Requests` with a
problem body and a `Retry-After` header.

## Algorithm: token bucket

`app/ds/token_bucket.py`. Each client has a bucket holding up to `capacity` tokens, refilled
continuously at `capacity / per_seconds` tokens per second. A request spends one token, or is
rejected if none is left.

- **Bursts are allowed** up to `capacity`, but the long-run rate can't exceed the refill rate.
  Over any period of length T, at most `capacity + rate × T` requests get through; a
  Hypothesis property test checks exactly that.
- **`Retry-After` is exact**: the time until the next token. A property test checks that
  waiting that long always succeeds, including at large clock values, where floating-point
  rounding would otherwise make the wait fall short. Hypothesis found that case: the
  tolerance now scales with the clock's precision (`math.ulp(now)`).
- **Pure**: the caller passes the current time, so the module does no I/O and tests are
  deterministic.
- **Bounded memory**: `KeyedRateLimiter` keeps at most `max_keys` buckets (default 10,000) and
  drops the least recently used. A dropped client starts again with a full bucket, so
  eviction errs on the side of allowing requests.

All operations are O(1).

## Using it

```python
from fastapi import Depends
from app.core.rate_limit import rate_limit

@router.post("/login", dependencies=[Depends(rate_limit("login", capacity=5, per_seconds=60))])
```

Routes using the same `name` share one budget. Limiters live on `app.state`, so each app
instance (including each test's) has its own.

| Limiter | Limit | Applies to |
|---|---|---|
| `login` | 5 / minute | `POST /v1/auth/login` (the password-guessing target) |
| `register` | 10 / hour | `POST /v1/auth/register` |
| `refresh` | 30 / minute | `POST /v1/auth/refresh` |
| `logout` | 30 / minute | `POST /v1/auth/logout` |
| `public_read` | 120 / minute | `GET /v1/snippets/{id}`, `GET /v1/public/snippets` |
| `search` | 120 / minute | `GET /v1/search/suggest` |
| `shared_read` | 60 / minute | `GET /v1/shared/{token}` |
| `exports` (per **user**) | 5 / hour | `POST /v1/exports` |
| `user_writes` (per **user**) | 60 / minute | create, update, delete snippet |
| `user_reads` (per **user**) | 300 / minute | list your snippets, `GET /v1/users/me` |
| `metrics` | 30 / minute | `GET /metrics` |

## Known trade-offs

- **Per process.** Buckets live in each API process's memory. With N replicas, a client can
  make up to N times the limit. A Redis-backed limiter would fix this at the cost of a network
  round trip per request.
- **Clients are identified by IP.** uvicorn substitutes the `X-Forwarded-For` address only
  for connections from `--forwarded-allow-ips` (default `127.0.0.1`). Behind nginx, set it to
  nginx's address: otherwise every request appears to come from the proxy and all clients
  share one bucket. Never set it to `*` on a server reachable directly, or clients could
  choose their own key by sending the header.
