"""The authenticated user's own account."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api import V1_PREFIX
from app.api.deps import CurrentUser, user_rate_limit
from app.api.schemas.auth import UserResponse

router = APIRouter(prefix=f"{V1_PREFIX}/users", tags=["users"])


@router.get(
    "/me",
    summary="Get the current user",
    response_model=UserResponse,
    dependencies=[Depends(user_rate_limit("user_reads", capacity=300, per_seconds=60))],
)
async def get_me(user: CurrentUser) -> UserResponse:
    return UserResponse.model_validate(user)
