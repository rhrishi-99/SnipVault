"""Exporting a user's snippets as a background job.

Flow:
1. ``POST /v1/exports``: ``request_export`` records "job → owner" in Redis,
   then enqueues the Celery task, and returns the job ID at once.
2. The worker runs ``build_export`` and stores the document as the task result
   (kept for ``export_result_ttl_seconds``).
3. ``GET /v1/exports/{job_id}``: ``export_status`` checks the caller owns the
   job, then reads its state and, when finished, its result.

The API never waits for a job (no ``.get()``/``.wait()``); ``JobQueue`` runs
Celery's blocking client calls in a worker thread.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, TypedDict, cast

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.celery import EXPORT_TASK, JobQueue, QueueUnavailableError
from app.core.errors import NotFoundError, ServiceUnavailableError
from app.core.redis import KEY_PREFIX, Unavailable, get_text
from app.db.models import Snippet

log = structlog.get_logger(__name__)

EXPORT_FORMAT_VERSION = 1
JOB_NOT_FOUND = "Export job not found"
QUEUE_UNAVAILABLE = "The export service is temporarily unavailable"

JobStatus = Literal["pending", "running", "succeeded", "failed"]
_CELERY_STATES: dict[str, JobStatus] = {
    "PENDING": "pending",
    "RECEIVED": "pending",
    "STARTED": "running",
    "RETRY": "running",
    "SUCCESS": "succeeded",
    "FAILURE": "failed",
    "REVOKED": "failed",
}


class ExportedSnippet(TypedDict):
    id: str
    title: str
    description: str | None
    code: str
    language: str
    tags: list[str]
    visibility: str
    views: int
    created_at: str
    updated_at: str


class ExportDocument(TypedDict):
    format_version: int
    exported_at: str
    user_id: str
    snippets: list[ExportedSnippet]


@dataclass(frozen=True, slots=True)
class ExportJob:
    job_id: str
    status: JobStatus
    result: ExportDocument | None


def _owner_key(job_id: str) -> str:
    return f"{KEY_PREFIX}export:{job_id}"


async def build_export(session: AsyncSession, user_id: uuid.UUID) -> ExportDocument:
    """All of a user's snippets, oldest first, as a JSON-serializable document.

    Runs in the Celery worker. Read-only, so a redelivered task is harmless.
    """
    snippets = await session.scalars(
        select(Snippet)
        .options(selectinload(Snippet.tags))
        .where(Snippet.owner_id == user_id)
        .order_by(Snippet.created_at, Snippet.id)
    )
    return {
        "format_version": EXPORT_FORMAT_VERSION,
        "exported_at": datetime.now(UTC).isoformat(),
        "user_id": str(user_id),
        "snippets": [
            {
                "id": str(s.id),
                "title": s.title,
                "description": s.description,
                "code": s.code,
                "language": s.language,
                "tags": sorted(tag.name for tag in s.tags),
                "visibility": s.visibility.value,
                "views": s.views,
                "created_at": s.created_at.isoformat(),
                "updated_at": s.updated_at.isoformat(),
            }
            for s in snippets
        ],
    }


async def request_export(
    queue: JobQueue, redis: Redis, user_id: uuid.UUID, *, ttl_seconds: int
) -> str:
    """Enqueue an export for ``user_id`` and return its job ID.

    Ownership is recorded *before* enqueueing, so a job can never exist without
    an owner; if Redis is down, nothing is enqueued.

    Raises:
        ServiceUnavailableError: If Redis (the queue) can't be reached.
    """
    job_id = str(uuid.uuid4())
    try:
        await redis.set(_owner_key(job_id), str(user_id), ex=ttl_seconds)
        await queue.enqueue(EXPORT_TASK, [str(user_id)], job_id=job_id)
    except (RedisError, OSError, QueueUnavailableError) as exc:
        log.warning("export_enqueue_failed", error=type(exc).__name__)
        raise ServiceUnavailableError(QUEUE_UNAVAILABLE) from exc
    log.info("export_requested", job_id=job_id)
    return job_id


async def export_status(
    queue: JobQueue, redis: Redis, job_id: str, user_id: uuid.UUID
) -> ExportJob:
    """State of an export job, with its document once it has succeeded.

    Raises:
        NotFoundError: If the job doesn't exist, has expired, or belongs to
            someone else (indistinguishable, so job IDs can't be probed).
        ServiceUnavailableError: If Redis can't be reached.
    """
    owner = await get_text(redis, _owner_key(job_id))
    if isinstance(owner, Unavailable):
        raise ServiceUnavailableError(QUEUE_UNAVAILABLE)
    if owner != str(user_id):
        raise NotFoundError(JOB_NOT_FOUND)

    try:
        state, payload = await queue.status(job_id)
    except QueueUnavailableError as exc:
        raise ServiceUnavailableError(QUEUE_UNAVAILABLE) from exc
    status = _CELERY_STATES.get(state, "pending")
    document = cast(ExportDocument, payload) if status == "succeeded" else None
    return ExportJob(job_id=job_id, status=status, result=document)
