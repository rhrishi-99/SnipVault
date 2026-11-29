"""Request and response models for snippets.

Inputs are normalized before validation: titles are stripped, languages and
tags lowercased, duplicate tags removed (keeping first-seen order).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.core.domain import (
    CODE_MAX_BYTES,
    DESCRIPTION_MAX_LENGTH,
    LANGUAGE_PATTERN,
    TAG_PATTERN,
    TAGS_PER_SNIPPET_MAX,
    TITLE_MAX_LENGTH,
    Visibility,
)


def _lower_stripped(value: object) -> object:
    return value.strip().lower() if isinstance(value, str) else value


def _within_code_limit(code: str) -> str:
    if len(code.encode()) > CODE_MAX_BYTES:
        raise ValueError(f"code must be at most {CODE_MAX_BYTES // 1024} KB (UTF-8)")
    return code


def _unique(tags: list[str]) -> list[str]:
    return list(dict.fromkeys(tags))


Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=TITLE_MAX_LENGTH)
]
Description = Annotated[str, StringConstraints(max_length=DESCRIPTION_MAX_LENGTH)]
Code = Annotated[str, StringConstraints(min_length=1), AfterValidator(_within_code_limit)]
Language = Annotated[
    str, BeforeValidator(_lower_stripped), StringConstraints(pattern=LANGUAGE_PATTERN)
]
TagName = Annotated[str, BeforeValidator(_lower_stripped), StringConstraints(pattern=TAG_PATTERN)]
Tags = Annotated[list[TagName], AfterValidator(_unique), Field(max_length=TAGS_PER_SNIPPET_MAX)]


class SnippetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Title
    description: Description | None = None
    code: Code
    language: Language
    tags: Tags = Field(default_factory=list)
    visibility: Visibility = Visibility.PRIVATE


class SnippetUpdate(BaseModel):
    """Partial update: only fields present in the request body change.

    ``description`` may be set to null to clear it; the other fields can't be null.
    """

    model_config = ConfigDict(extra="forbid")

    title: Title | None = None
    description: Description | None = None
    code: Code | None = None
    language: Language | None = None
    tags: Tags | None = None
    visibility: Visibility | None = None

    @model_validator(mode="after")
    def _only_description_is_nullable(self) -> Self:
        nulls = sorted(
            name for name in self.model_fields_set - {"description"} if getattr(self, name) is None
        )
        if nulls:
            raise ValueError(f"cannot be null: {', '.join(nulls)}")
        return self


class SnippetSummary(BaseModel):
    """A snippet in a list: everything except the code itself."""

    id: uuid.UUID
    owner_id: uuid.UUID
    title: str
    description: str | None
    language: str
    tags: list[str]
    visibility: Visibility
    views: int
    created_at: datetime
    updated_at: datetime


class SnippetResponse(SnippetSummary):
    code: str


class SnippetPage(BaseModel):
    items: list[SnippetSummary]
    next_cursor: str | None = Field(
        description="Pass as `cursor` to fetch the next page; null on the last page"
    )
