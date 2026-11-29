"""Autocomplete for public snippet titles and tags."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api import V1_PREFIX
from app.api.deps import RedisClient, Search, Session
from app.api.schemas.search import SuggestionItem, SuggestResponse
from app.core.domain import TITLE_MAX_LENGTH
from app.core.rate_limit import rate_limit

router = APIRouter(prefix=f"{V1_PREFIX}/search", tags=["search"])

SUGGEST_LIMIT_DEFAULT = 10
SUGGEST_LIMIT_MAX = 20


@router.get(
    "/suggest",
    summary="Autocomplete public titles and tags",
    response_model=SuggestResponse,
    # Unauthenticated, and called on every keystroke: generous but bounded.
    dependencies=[Depends(rate_limit("search", capacity=120, per_seconds=60))],
)
async def suggest(
    session: Session,
    redis: RedisClient,
    index: Search,
    q: Annotated[
        str, Query(min_length=1, max_length=TITLE_MAX_LENGTH, description="Prefix typed so far")
    ],
    limit: Annotated[int, Query(ge=1, le=SUGGEST_LIMIT_MAX)] = SUGGEST_LIMIT_DEFAULT,
) -> SuggestResponse:
    suggestions = await index.suggest(session, redis, q, limit)
    return SuggestResponse(
        suggestions=[SuggestionItem(text=s.text, kind=s.kind) for s in suggestions]
    )
