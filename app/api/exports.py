"""Export jobs: start one (returns immediately), then poll its status."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request, Response, status

from app.api import V1_PREFIX
from app.api.deps import CurrentUser, Jobs, RedisClient, user_rate_limit
from app.api.schemas.jobs import ExportDocumentModel, ExportStarted, ExportStatusResponse
from app.core.config import Settings
from app.services import exports as export_service

router = APIRouter(prefix=f"{V1_PREFIX}/exports", tags=["exports"])


@router.post(
    "",
    summary="Start exporting all your snippets",
    response_model=ExportStarted,
    status_code=status.HTTP_202_ACCEPTED,
    # Each export reads every snippet the user has: a handful per hour is plenty.
    dependencies=[Depends(user_rate_limit("exports", capacity=5, per_seconds=3600))],
)
async def start_export(
    request: Request, response: Response, user: CurrentUser, queue: Jobs, redis: RedisClient
) -> ExportStarted:
    settings: Settings = request.app.state.settings
    job_id = await export_service.request_export(
        queue, redis, user.id, ttl_seconds=settings.export_result_ttl_seconds
    )
    status_url = f"{V1_PREFIX}/exports/{job_id}"
    response.headers["Location"] = status_url
    return ExportStarted(job_id=job_id, status_url=status_url)


@router.get(
    "/{job_id}",
    summary="Get an export job's status and, when done, its result",
    response_model=ExportStatusResponse,
    dependencies=[Depends(user_rate_limit("user_reads", capacity=300, per_seconds=60))],
)
async def get_export(
    job_id: uuid.UUID, user: CurrentUser, queue: Jobs, redis: RedisClient
) -> ExportStatusResponse:
    job = await export_service.export_status(queue, redis, str(job_id), user.id)
    result = ExportDocumentModel.model_validate(job.result) if job.result is not None else None
    return ExportStatusResponse(job_id=job.job_id, status=job.status, result=result)
