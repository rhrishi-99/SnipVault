"""Request and response models for share links and export jobs."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.domain import SHARE_LINK_MAX_HOURS, SHARE_LINK_MIN_HOURS


class ShareLinkCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ttl_hours: int = Field(
        default=24,
        ge=SHARE_LINK_MIN_HOURS,
        le=SHARE_LINK_MAX_HOURS,
        description="Lifetime in hours, 1 to 168 (7 days)",
    )


class ShareLinkResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    snippet_id: uuid.UUID
    expires_at: datetime
    revoked_at: datetime | None
    created_at: datetime


class CreatedShareLinkResponse(ShareLinkResponse):
    token: str = Field(description="Shown only now; only its hash is stored")
    url: str = Field(description="Path anyone can GET to read the snippet")


class ExportStarted(BaseModel):
    job_id: str
    status_url: str


class ExportedSnippetItem(BaseModel):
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


class ExportDocumentModel(BaseModel):
    format_version: int
    exported_at: str
    user_id: str
    snippets: list[ExportedSnippetItem]


class ExportStatusResponse(BaseModel):
    job_id: str
    status: Literal["pending", "running", "succeeded", "failed"]
    result: ExportDocumentModel | None = Field(
        description="The export, once `status` is `succeeded`; kept for 1 hour"
    )
