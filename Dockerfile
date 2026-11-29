# syntax=docker/dockerfile:1
#
# One image for every process; the command picks the role:
#   API     (default CMD)  uvicorn, one process per container; scale with replicas
#   worker                 celery -A app.workers worker --pool=threads ...
#   beat                   celery -A app.workers beat ...
#   migrate                alembic upgrade head

# ---------------------------------------------------------------- build
FROM python:3.12.11-slim-bookworm AS build

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv

# Use the image's Python (pyproject prefers uv-managed ones for local dev),
# precompile bytecode for faster start-up, and copy files out of uv's cache.
ENV UV_PYTHON_PREFERENCE=only-system \
    UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

# Dependencies first, in their own layer: rebuilt only when the lockfile changes.
COPY pyproject.toml uv.lock .python-version ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project

COPY alembic.ini ./
COPY app ./app

# ---------------------------------------------------------------- runtime
FROM python:3.12.11-slim-bookworm AS runtime

# An unprivileged user with a fixed UID (Kubernetes runAsNonRoot can verify it).
RUN groupadd --system --gid 10001 snipvault \
 && useradd --system --uid 10001 --gid snipvault --no-create-home --shell /usr/sbin/nologin snipvault

WORKDIR /app
COPY --from=build --chown=root:root /app /app

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

USER 10001
EXPOSE 8000

# Liveness only (no database check), matching GET /v1/health's contract.
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(urllib.request.urlopen('http://127.0.0.1:8000/v1/health', timeout=2).status != 200)"]

# --proxy-headers: trust X-Forwarded-For from FORWARDED_ALLOW_IPS (set by the deployment;
# the image default trusts nobody). Graceful shutdown lets in-flight requests finish on SIGTERM.
ENV FORWARDED_ALLOW_IPS=""
CMD ["uvicorn", "app.main:create_app", "--factory", \
     "--host", "0.0.0.0", "--port", "8000", \
     "--no-access-log", "--proxy-headers", \
     "--timeout-graceful-shutdown", "20"]
