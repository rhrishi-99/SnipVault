"""The authenticated user's own account."""

from __future__ import annotations

from fastapi import APIRouter

from app.api import V1_PREFIX
from app.api.deps import CurrentUser
from app.api.schemas.auth import UserResponse

router = APIRouter(prefix=f"{V1_PREFIX}/users", tags=["users"])


@router.get("/me", summary="Get the current user", response_model=UserResponse)
async def get_me(user: CurrentUser) -> UserResponse:
    return UserResponse.model_validate(user)
