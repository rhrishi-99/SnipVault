"""Share links: create/list/revoke (owner), and read a snippet through a link (anyone)."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Response, status

from app.api import V1_PREFIX
from app.api.deps import Cache, CurrentUser, Session, user_rate_limit
from app.api.schemas.jobs import CreatedShareLinkResponse, ShareLinkCreate, ShareLinkResponse
from app.api.schemas.snippets import SnippetResponse
from app.api.snippets import snippet_response
from app.core.rate_limit import rate_limit
from app.services import share_links as share_service

router = APIRouter(prefix=V1_PREFIX, tags=["share links"])

_owner_writes = Depends(user_rate_limit("user_writes", capacity=60, per_seconds=60))
_owner_reads = Depends(user_rate_limit("user_reads", capacity=300, per_seconds=60))

# 256-bit token_urlsafe output is 43 characters; the bounds reject junk early.
Token = Annotated[str, Path(min_length=20, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")]


@router.post(
    "/snippets/{snippet_id}/share-links",
    summary="Create a share link",
    response_model=CreatedShareLinkResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[_owner_writes],
)
async def create_share_link(
    snippet_id: uuid.UUID, body: ShareLinkCreate, user: CurrentUser, session: Session
) -> CreatedShareLinkResponse:
    created = await share_service.create_share_link(
        session, snippet_id, user.id, ttl=timedelta(hours=body.ttl_hours)
    )
    base = ShareLinkResponse.model_validate(created.link)
    return CreatedShareLinkResponse(
        **base.model_dump(), token=created.token, url=f"{V1_PREFIX}/shared/{created.token}"
    )


@router.get(
    "/snippets/{snippet_id}/share-links",
    summary="List a snippet's share links",
    response_model=list[ShareLinkResponse],
    dependencies=[_owner_reads],
)
async def list_share_links(
    snippet_id: uuid.UUID, user: CurrentUser, session: Session
) -> list[ShareLinkResponse]:
    links = await share_service.list_share_links(session, snippet_id, user.id)
    return [ShareLinkResponse.model_validate(link) for link in links]


@router.delete(
    "/snippets/{snippet_id}/share-links/{link_id}",
    summary="Revoke a share link",
    response_model=None,
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[_owner_writes],
)
async def revoke_share_link(
    snippet_id: uuid.UUID, link_id: uuid.UUID, user: CurrentUser, session: Session
) -> Response:
    await share_service.revoke_share_link(session, snippet_id, link_id, user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/shared/{token}",
    summary="Read a snippet through a share link (counts a view)",
    response_model=SnippetResponse,
    # Unauthenticated: limited per IP. Tokens are 256-bit, so this is about
    # load, not guessing.
    dependencies=[Depends(rate_limit("shared_read", capacity=60, per_seconds=60))],
)
async def read_shared(token: Token, session: Session, cache: Cache) -> SnippetResponse:
    view = await share_service.view_shared_snippet(session, cache, token)
    return snippet_response(view.content, view.views)
