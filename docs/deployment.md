# Deployment

## The image

One image (`Dockerfile`) for every process; the command picks the role.

| Role | Command | Notes |
|---|---|---|
| API | default `CMD`: `uvicorn app.main:create_app --factory ...` | one process per container |
| Worker | `celery -A app.workers worker --pool=threads --concurrency=4` | metrics on :9101 |
| Beat | `celery -A app.workers beat --schedule=/tmp/celerybeat-schedule` | run exactly one |
| Migrate | `alembic upgrade head` | one-off, before the API starts |

- **Two stages**: dependencies are installed with `uv sync --locked --no-dev` in a build stage
  (cached in their own layer, rebuilt only when `uv.lock` changes); the runtime stage gets only
  the virtualenv and the code. No compilers, no uv, no tests or docs in the final image.
- **Non-root**: runs as UID 10001 with no home directory or shell. Code is owned by root and
  read-only to the app user.
- **No secrets in the image**: `.dockerignore` excludes `.env`; configuration comes from
  `SNIPVAULT_*` environment variables at runtime.
- **Health check**: `GET /v1/health` (liveness only, by design).
- **Graceful shutdown**: on SIGTERM, uvicorn stops accepting connections and gives in-flight
  requests up to 20 s.

### One process per container

The API runs a single uvicorn process and scales by adding containers, rather than running
several worker processes per container (gunicorn). Several things are deliberately per-process:
the L1 cache, the autocomplete index, rate-limit buckets, and Prometheus metrics. With several
processes per container, metrics would need Prometheus's multiprocess mode, and rate limits
would loosen by the process count, invisibly. One process per container keeps each replica a
unit that metrics and limits describe accurately. This is also the usual pattern on Kubernetes.
The worker follows the same rule with `--pool=threads`.

## docker compose: the full stack

```bash
cp .env.example .env              # then set SNIPVAULT_JWT_SECRET to a random value
docker compose up --build         # http://localhost:8080
docker compose --profile observability up --build   # + Prometheus :9090, Grafana :3000
```

```
client ──► nginx :8080 ──► api :8000 ──► Postgres, Redis
                                 └─────► Redis queue ──► worker ◄── beat (schedule)
           Prometheus ──scrapes──► api /metrics, worker :9101
```

- `migrate` runs first; the API and worker start only after it exits successfully.
- The API isn't published: only nginx is. Prometheus scrapes the API and worker directly on
  the internal network.

## nginx

`infra/nginx/nginx.conf`:

| Does | Why |
|---|---|
| Sets `X-Forwarded-For` to the connecting address, **overwriting** what the client sent | Rate limits key on the real client; a client can't pick its own key (verified: six bad logins claiming six different IPs still hit the limit) |
| Generates `X-Request-ID` | nginx's access log and the app's logs share one ID per request |
| `location = /metrics { return 404; }` | metrics are internal |
| `client_max_body_size 256k` | a little over the largest valid snippet; bigger bodies get `413` before reaching the API |
| `server_tokens off`, `nosniff`, `X-Frame-Options DENY`, `Referrer-Policy no-referrer` | basic hardening |
| JSON access log | same format family as the app's logs |

uvicorn trusts `X-Forwarded-For` only from `FORWARDED_ALLOW_IPS`. In compose it's `*`, which is
safe only because the API is reachable solely from inside the compose network. Behind any
other proxy, set it to that proxy's address.

## CI

`.github/workflows/ci.yml` runs on every pull request and on `main`:

| Job | Checks |
|---|---|
| Lint and type check | Ruff lint, Ruff format, `mypy --strict` |
| Tests and coverage | full suite (Postgres, Redis, and a Celery worker via testcontainers) with warnings as errors; 85% overall coverage gate; 100% on `app/ds/` |
| Validate configs | `promtool` on both Prometheus configs and the alert rules; `nginx -t`; compose file; `actionlint` on the workflows; kustomize + kubeconform on the Kubernetes manifests; `terraform fmt` + `validate` |
| Docker image and full-stack smoke test | builds the image, starts the whole compose stack, checks the API runs as non-root, and runs `tests/smoke/stack_smoke.py` through nginx (health, hidden metrics, auth, snippets, cache, autocomplete, an export through the worker, share links) |

Merges go through pull requests, squash-merged, with CI green. The config job also validates
the Kubernetes manifests and the Terraform ([infrastructure.md](infrastructure.md)).

## Beyond compose

Production on Kubernetes (EKS) with managed Postgres and Redis is described in
[infrastructure.md](infrastructure.md): same image, same roles, with the migrate step as a
Job and nginx's job done by an ingress controller.
