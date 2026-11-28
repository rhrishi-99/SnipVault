"""Every error the API returns is an RFC 7807 problem with the request ID."""

from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI

from app.core.errors import PROBLEM_JSON, ConflictError, NotFoundError


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    """The real app plus a few routes that fail in known ways."""

    @app.get("/test/not-found")
    async def not_found() -> None:
        raise NotFoundError("Snippet not found")

    @app.get("/test/conflict")
    async def conflict() -> None:
        raise ConflictError("Email already registered")

    @app.get("/test/items/{item_id}")
    async def get_item(item_id: int) -> dict[str, int]:
        return {"item_id": item_id}

    @app.get("/test/crash")
    async def crash() -> None:
        raise RuntimeError("secret internal detail")

    return app


def assert_problem(response: httpx.Response, status: int) -> dict[str, object]:
    assert response.status_code == status
    assert response.headers["content-type"] == PROBLEM_JSON
    body: dict[str, object] = response.json()
    assert body["status"] == status
    assert body["type"] == "about:blank"
    assert body["request_id"] == response.headers["x-request-id"]
    return body


async def test_unknown_route_is_404_problem(client: httpx.AsyncClient) -> None:
    body = assert_problem(await client.get("/v1/does-not-exist"), 404)

    assert body["title"] == "Not Found"


@pytest.mark.parametrize(
    ("path", "status", "detail"),
    [
        ("/test/not-found", 404, "Snippet not found"),
        ("/test/conflict", 409, "Email already registered"),
    ],
)
async def test_app_errors_map_to_their_status(
    client: httpx.AsyncClient, path: str, status: int, detail: str
) -> None:
    body = assert_problem(await client.get(path), status)

    assert body["detail"] == detail


async def test_validation_error_lists_fields_without_echoing_input(
    client: httpx.AsyncClient,
) -> None:
    body = assert_problem(await client.get("/test/items/not-a-number"), 422)

    assert body["errors"] == [
        {
            "loc": ["path", "item_id"],
            "msg": "Input should be a valid integer, unable to parse string as an integer",
            "type": "int_parsing",
        }
    ]
    assert "not-a-number" not in str(body)


async def test_unhandled_exception_is_500_problem_without_internals(
    client: httpx.AsyncClient,
) -> None:
    response = await client.get("/test/crash")
    body = assert_problem(response, 500)

    assert body["detail"] == "An unexpected error occurred."
    assert "secret internal detail" not in response.text
