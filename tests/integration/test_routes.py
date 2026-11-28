"""Guards on how routes are declared."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.routing import APIRoute

from app.api.router import FEATURE_ROUTERS

OPS_PATHS = {"/metrics"}


def test_every_api_route_path_is_the_full_v1_template() -> None:
    # The middleware labels metrics with route.path; it must include /v1.
    paths = [
        route.path
        for router in FEATURE_ROUTERS
        for route in router.routes
        if isinstance(route, APIRoute)
    ]

    assert paths
    assert all(path.startswith("/v1/") for path in paths), paths


def test_every_route_has_summary(app: FastAPI) -> None:
    schema = app.openapi()

    missing = [
        f"{method.upper()} {path}"
        for path, operations in schema["paths"].items()
        for method, operation in operations.items()
        if not operation.get("summary")
    ]
    assert missing == []


def test_ops_routes_stay_out_of_the_versioned_api(app: FastAPI) -> None:
    schema_paths = set(app.openapi()["paths"])

    assert OPS_PATHS.isdisjoint(schema_paths)
