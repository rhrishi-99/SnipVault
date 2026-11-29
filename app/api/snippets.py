"""Snippet endpoints: the caller's own snippets, single-snippet access, and the public feed."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from app.api import V1_PREFIX
from app.api.deps import CurrentUser, OptionalUser, Session
from app.api.schemas.snippets import (
    Language,
    SnippetCreate,
    SnippetPage,
    SnippetResponse,
    SnippetSummary,
    SnippetUpdate,
    TagName,
)
from app.core.domain import PAGE_SIZE_DEFAULT, PAGE_SIZE_MAX
from app.core.rate_limit import rate_limit
from app.db.models import Snippet
from app.services import snippets as snippet_service
from app.services.pagination import Page

router = APIRouter(prefix=V1_PREFIX, tags=["snippets"])

# Reachable without logging in, so rate-limited per client IP.
_public_read_limit = Depends(rate_limit("public_read", capacity=120, per_seconds=60))

Cursor = Annotated[
    str | None, Query(max_length=512, description="`next_cursor` from the previous page")
]
Limit = Annotated[int, Query(ge=1, le=PAGE_SIZE_MAX)]


def _summary_fields(snippet: Snippet) -> dict[str, object]:
    return {
        "id": snippet.id,
        "owner_id": snippet.owner_id,
        "title": snippet.title,
        "description": snippet.description,
        "language": snippet.language,
        "tags": sorted(tag.name for tag in snippet.tags),
        "visibility": snippet.visibility,
        "views": snippet.views,
        "created_at": snippet.created_at,
        "updated_at": snippet.updated_at,
    }


def _detail(snippet: Snippet) -> SnippetResponse:
    return SnippetResponse.model_validate(_summary_fields(snippet) | {"code": snippet.code})


def _page(page: Page[Snippet]) -> SnippetPage:
    return SnippetPage(
        items=[SnippetSummary.model_validate(_summary_fields(s)) for s in page.items],
        next_cursor=page.next_cursor,
    )


@router.post(
    "/snippets",
    summary="Create a snippet",
    response_model=SnippetResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_snippet(
    body: SnippetCreate, user: CurrentUser, session: Session
) -> SnippetResponse:
    new = snippet_service.NewSnippet(
        title=body.title,
        description=body.description,
        code=body.code,
        language=body.language,
        visibility=body.visibility,
        tags=body.tags,
    )
    return _detail(await snippet_service.create_snippet(session, user.id, new))


@router.get("/snippets", summary="List your snippets", response_model=SnippetPage)
async def list_my_snippets(
    user: CurrentUser,
    session: Session,
    tag: Annotated[TagName | None, Query(description="Only snippets with this tag")] = None,
    language: Annotated[
        Language | None, Query(description="Only snippets in this language")
    ] = None,
    cursor: Cursor = None,
    limit: Limit = PAGE_SIZE_DEFAULT,
) -> SnippetPage:
    page = await snippet_service.list_own_snippets(
        session, user.id, tag=tag, language=language, cursor=cursor, limit=limit
    )
    return _page(page)


@router.get(
    "/snippets/{snippet_id}",
    summary="Get a snippet (counts a view)",
    response_model=SnippetResponse,
    dependencies=[_public_read_limit],
)
async def get_snippet(
    snippet_id: uuid.UUID, viewer: OptionalUser, session: Session
) -> SnippetResponse:
    viewer_id = viewer.id if viewer is not None else None
    return _detail(await snippet_service.view_snippet(session, snippet_id, viewer_id))


@router.patch(
    "/snippets/{snippet_id}", summary="Update your snippet", response_model=SnippetResponse
)
async def update_snippet(
    snippet_id: uuid.UUID, body: SnippetUpdate, user: CurrentUser, session: Session
) -> SnippetResponse:
    changes: snippet_service.SnippetChanges = body.model_dump(exclude_unset=True)  # type: ignore[assignment]  # keys and types match SnippetUpdate's fields
    return _detail(await snippet_service.update_snippet(session, snippet_id, user.id, changes))


@router.delete(
    "/snippets/{snippet_id}",
    summary="Delete your snippet",
    response_model=None,
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_snippet(snippet_id: uuid.UUID, user: CurrentUser, session: Session) -> Response:
    await snippet_service.delete_snippet(session, snippet_id, user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/public/snippets",
    summary="Public feed, newest first",
    response_model=SnippetPage,
    dependencies=[_public_read_limit],
)
async def list_public_snippets(
    session: Session, cursor: Cursor = None, limit: Limit = PAGE_SIZE_DEFAULT
) -> SnippetPage:
    return _page(await snippet_service.list_public_snippets(session, cursor=cursor, limit=limit))
