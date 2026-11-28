"""Request middleware: request IDs, access logs, metrics, and the last-resort 500.

Written as raw ASGI rather than Starlette's ``BaseHTTPMiddleware``: it is
faster, and it doesn't break context variables or streaming responses.
"""

from __future__ import annotations

import re
import time
import uuid
from http import HTTPStatus

import structlog
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import REQUEST_ID_HEADER, problem_response
from app.core.metrics import HTTP_REQUEST_DURATION, HTTP_REQUESTS

log = structlog.get_logger(__name__)

# Accept a caller's request ID (e.g. from nginx) only if it's short and harmless,
# so it can't be used to inject junk into logs or response headers.
_VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,128}")
_HEADER_BYTES = REQUEST_ID_HEADER.lower().encode()
UNMATCHED_ROUTE = "<unmatched>"


def _incoming_request_id(scope: Scope) -> str | None:
    for name, value in scope["headers"]:
        if name == _HEADER_BYTES:
            candidate = value.decode("latin-1")
            return candidate if _VALID_REQUEST_ID.fullmatch(candidate) else None
    return None


def _route_template(scope: Scope) -> str:
    # FastAPI stores the matched route in the scope; its path is the template
    # ("/v1/snippets/{id}"), which keeps metric labels low-cardinality.
    route = scope.get("route")
    path = getattr(route, "path", None)
    return path if isinstance(path, str) else UNMATCHED_ROUTE


class RequestContextMiddleware:
    """Outermost middleware; wraps every HTTP request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _incoming_request_id(scope) or uuid.uuid4().hex
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)

        status = HTTPStatus.INTERNAL_SERVER_ERROR.value
        response_started = False
        start = time.perf_counter()

        async def send_with_request_id(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status = message["status"]
                headers = [(k, v) for k, v in message.get("headers", []) if k != _HEADER_BYTES]
                headers.append((_HEADER_BYTES, request_id.encode()))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception:
            log.exception("unhandled_exception", method=scope["method"], path=scope["path"])
            if response_started:
                raise  # Too late to send a clean error; let the server close the connection.
            status = HTTPStatus.INTERNAL_SERVER_ERROR.value
            response = problem_response(status, "An unexpected error occurred.")
            await response(scope, receive, send)
        finally:
            duration = time.perf_counter() - start
            route = _route_template(scope)
            HTTP_REQUESTS.labels(scope["method"], route, str(status)).inc()
            HTTP_REQUEST_DURATION.labels(scope["method"], route).observe(duration)
            log.info(
                "request",
                method=scope["method"],
                route=route,
                status=status,
                duration_ms=round(duration * 1000, 2),
            )
