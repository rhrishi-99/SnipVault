"""Shared FastAPI dependencies.

``get_current_user`` is the only way route code learns who is calling. Nothing
else decodes access tokens.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Annotated

import structlog
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.celery import JobQueue
from app.core.errors import AuthenticationError
from app.core.rate_limit import check_rate_limit
from app.core.security import PasswordHasher, Tokens
from app.db.models import User
from app.db.session import get_session
from app.services.auth import get_user
from app.services.cache import SnippetCache
from app.services.search import SearchIndex

_bearer = HTTPBearer(auto_error=False, description="Access token from POST /v1/auth/login")


def get_password_hasher(request: Request) -> PasswordHasher:
    hasher: PasswordHasher = request.app.state.password_hasher
    return hasher


def get_tokens(request: Request) -> Tokens:
    tokens: Tokens = request.app.state.tokens
    return tokens


def get_redis(request: Request) -> Redis:
    redis: Redis = request.app.state.redis
    return redis


def get_job_queue(request: Request) -> JobQueue:
    queue: JobQueue = request.app.state.job_queue
    return queue


def get_snippet_cache(request: Request) -> SnippetCache:
    cache: SnippetCache = request.app.state.snippet_cache
    return cache


def get_search_index(request: Request) -> SearchIndex:
    index: SearchIndex = request.app.state.search_index
    return index


Session = Annotated[AsyncSession, Depends(get_session)]
Hasher = Annotated[PasswordHasher, Depends(get_password_hasher)]
TokenIssuer = Annotated[Tokens, Depends(get_tokens)]
RedisClient = Annotated[Redis, Depends(get_redis)]
Cache = Annotated[SnippetCache, Depends(get_snippet_cache)]
Search = Annotated[SearchIndex, Depends(get_search_index)]
Jobs = Annotated[JobQueue, Depends(get_job_queue)]


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    session: Session,
    tokens: TokenIssuer,
) -> User:
    """Authenticate the request from its ``Authorization: Bearer <access token>`` header.

    Also binds ``user_id`` into the logging context, so every later log line
    for this request (including the access log) carries it.

    Raises:
        AuthenticationError: If the header is missing, the token is invalid or
            not an access token, or the account no longer exists.
    """
    if credentials is None:
        raise AuthenticationError("Missing bearer token")
    claims = tokens.decode(credentials.credentials, expected_type="access")
    user = await get_user(session, claims.user_id)
    if user is None:
        raise AuthenticationError("Invalid or expired access token")
    structlog.contextvars.bind_contextvars(user_id=str(user.id))
    return user


async def get_optional_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    session: Session,
    tokens: TokenIssuer,
) -> User | None:
    """Like ``get_current_user``, but anonymous callers get None instead of a 401.

    A token that *is* sent must still be valid: a bad token is a 401, never a
    silent downgrade to anonymous.
    """
    if credentials is None:
        return None
    return await get_current_user(credentials, session, tokens)


CurrentUser = Annotated[User, Depends(get_current_user)]
OptionalUser = Annotated[User | None, Depends(get_optional_user)]


def user_rate_limit(
    name: str, *, capacity: int, per_seconds: float
) -> Callable[[Request, User], Awaitable[None]]:
    """Per-user rate limit for authenticated endpoints (keyed by user ID, not IP).

    Keying by user means people behind one shared IP (an office, a phone
    carrier) don't share a budget, and one account can't dodge its limit by
    switching networks. It also authenticates the request: FastAPI runs
    ``get_current_user`` once per request even when several dependencies need it.
    """

    async def enforce(request: Request, user: CurrentUser) -> None:
        check_rate_limit(
            request, name, key=f"user:{user.id}", capacity=capacity, per_seconds=per_seconds
        )

    return enforce
