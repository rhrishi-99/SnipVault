"""Registration, login, token refresh, and logout."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status

from app.api import V1_PREFIX
from app.api.deps import Hasher, Session, TokenIssuer
from app.api.schemas.auth import (
    LoginRequest,
    RefreshRequest,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)
from app.core.rate_limit import rate_limit
from app.services import auth as auth_service

router = APIRouter(prefix=f"{V1_PREFIX}/auth", tags=["auth"])


def _tokens(pair: auth_service.TokenPair) -> TokenResponse:
    return TokenResponse(
        access_token=pair.access_token,
        refresh_token=pair.refresh_token,
        expires_in=pair.expires_in,
    )


@router.post(
    "/register",
    summary="Create an account",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("register", capacity=10, per_seconds=3600))],
)
async def register(body: RegisterRequest, session: Session, hasher: Hasher) -> UserResponse:
    user = await auth_service.register_user(
        session, hasher, email=body.email, password=body.password.get_secret_value()
    )
    return UserResponse.model_validate(user)


@router.post(
    "/login",
    summary="Log in and receive tokens",
    response_model=TokenResponse,
    # The main target of password guessing: 5 attempts per minute per client.
    dependencies=[Depends(rate_limit("login", capacity=5, per_seconds=60))],
)
async def login(
    body: LoginRequest, session: Session, hasher: Hasher, tokens: TokenIssuer
) -> TokenResponse:
    user = await auth_service.authenticate(
        session, hasher, email=body.email, password=body.password.get_secret_value()
    )
    return _tokens(await auth_service.issue_token_pair(session, tokens, user.id))


@router.post(
    "/refresh",
    summary="Exchange a refresh token for a new token pair",
    response_model=TokenResponse,
    dependencies=[Depends(rate_limit("refresh", capacity=30, per_seconds=60))],
)
async def refresh(body: RefreshRequest, session: Session, tokens: TokenIssuer) -> TokenResponse:
    return _tokens(await auth_service.rotate_refresh_token(session, tokens, body.refresh_token))


@router.post(
    "/logout",
    summary="Revoke a refresh token",
    response_model=None,
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(rate_limit("logout", capacity=30, per_seconds=60))],
)
async def logout(body: RefreshRequest, session: Session, tokens: TokenIssuer) -> Response:
    await auth_service.revoke_refresh_token(session, tokens, body.refresh_token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
