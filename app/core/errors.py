"""RFC 7807 problem responses and the exception handlers that produce them.

Every error the API returns has ``Content-Type: application/problem+json`` and a
body like::

    {"type": "about:blank", "title": "Not Found", "status": 404,
     "detail": "Snippet not found", "request_id": "3f2a..."}
"""

from __future__ import annotations

from collections.abc import Mapping
from http import HTTPStatus
from typing import NotRequired, TypedDict

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

PROBLEM_JSON = "application/problem+json"
REQUEST_ID_HEADER = "X-Request-ID"


class FieldError(TypedDict):
    loc: list[str | int]
    msg: str
    type: str


class Problem(TypedDict):
    type: str
    title: str
    status: int
    detail: NotRequired[str]
    request_id: NotRequired[str]
    errors: NotRequired[list[FieldError]]


class AppError(Exception):
    """Base for errors services raise on purpose; each maps to an HTTP status."""

    status: HTTPStatus = HTTPStatus.BAD_REQUEST

    def __init__(self, detail: str, *, headers: Mapping[str, str] | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        self.headers: Mapping[str, str] = headers or {}


class BadRequestError(AppError):
    """Well-formed request whose content can't be used (e.g. a corrupted cursor)."""

    status = HTTPStatus.BAD_REQUEST


class NotFoundError(AppError):
    status = HTTPStatus.NOT_FOUND


class ConflictError(AppError):
    status = HTTPStatus.CONFLICT


class PermissionDeniedError(AppError):
    status = HTTPStatus.FORBIDDEN


class AuthenticationError(AppError):
    status = HTTPStatus.UNAUTHORIZED

    def __init__(self, detail: str) -> None:
        # RFC 6750: a 401 for a bearer-token API must say which scheme to use.
        super().__init__(detail, headers={"WWW-Authenticate": "Bearer"})


class ServiceUnavailableError(AppError):
    """A dependency the request needs (e.g. the job queue) is unreachable."""

    status = HTTPStatus.SERVICE_UNAVAILABLE

    def __init__(self, detail: str, retry_after_seconds: int = 30) -> None:
        super().__init__(detail, headers={"Retry-After": str(retry_after_seconds)})


class RateLimitedError(AppError):
    status = HTTPStatus.TOO_MANY_REQUESTS

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__(
            f"Too many requests. Retry in {retry_after_seconds} seconds.",
            headers={"Retry-After": str(retry_after_seconds)},
        )
        self.retry_after_seconds = retry_after_seconds


def current_request_id() -> str | None:
    """The request ID bound by the request middleware, if inside a request."""
    value = structlog.contextvars.get_contextvars().get("request_id")
    return value if isinstance(value, str) else None


def problem_response(
    status: int,
    detail: str | None = None,
    *,
    errors: list[FieldError] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    """Build an RFC 7807 ``application/problem+json`` response.

    Args:
        status: HTTP status code.
        detail: Human-readable explanation specific to this occurrence.
        errors: Per-field validation errors, for 422 responses.
        headers: Extra response headers (e.g. ``WWW-Authenticate``).

    Returns:
        A JSON response carrying the problem body and the request ID header.
    """
    body: Problem = {"type": "about:blank", "title": HTTPStatus(status).phrase, "status": status}
    if detail is not None:
        body["detail"] = detail
    if errors is not None:
        body["errors"] = errors
    all_headers = dict(headers or {})
    request_id = current_request_id()
    if request_id is not None:
        body["request_id"] = request_id
        all_headers[REQUEST_ID_HEADER] = request_id
    return JSONResponse(body, status_code=status, media_type=PROBLEM_JSON, headers=all_headers)


# Starlette types every handler as (Request, Exception); each one narrows the
# type itself and re-raises anything it was not registered for.


async def _app_error(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, AppError):
        raise exc
    return problem_response(exc.status, exc.detail, headers=exc.headers)


async def _http_error(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):
        raise exc
    detail = exc.detail if exc.detail != HTTPStatus(exc.status_code).phrase else None
    return problem_response(exc.status_code, detail, headers=exc.headers)


async def _validation_error(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, RequestValidationError):
        raise exc
    # Keep only location, message, and type: never echo the submitted input back.
    errors: list[FieldError] = [
        {"loc": list(err["loc"]), "msg": str(err["msg"]), "type": str(err["type"])}
        for err in exc.errors()
    ]
    return problem_response(
        HTTPStatus.UNPROCESSABLE_ENTITY, "Request validation failed", errors=errors
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Route every expected error type through ``problem_response``.

    Unexpected exceptions are turned into a 500 problem by the request
    middleware, which is the outermost layer and can always respond.
    """
    app.add_exception_handler(AppError, _app_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
