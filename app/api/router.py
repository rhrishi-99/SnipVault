"""Collects every versioned endpoint router.

No prefix here: each router carries ``V1_PREFIX`` itself (see ``app/api/__init__.py``).
To add a feature, append its router to ``FEATURE_ROUTERS``.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api import auth, exports, health, search, share_links, snippets, users

FEATURE_ROUTERS: tuple[APIRouter, ...] = (
    health.router,
    auth.router,
    users.router,
    snippets.router,
    search.router,
    share_links.router,
    exports.router,
)

api_router = APIRouter()
for _router in FEATURE_ROUTERS:
    api_router.include_router(_router)
