"""End-to-end smoke test against a running stack (``docker compose up``), through nginx.

    uv run python tests/smoke/stack_smoke.py [base_url]      # default http://localhost:8080

Exercises every container: nginx, API, Postgres, Redis, the Celery worker. Not
collected by pytest (no ``test_`` prefix); CI runs it after starting the stack.
Exits non-zero with a message on the first failed check. Standard library only.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
import uuid

Json = dict[str, object]


class Client:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")

    def call(
        self,
        method: str,
        path: str,
        body: object = None,
        token: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, Json, dict[str, str]]:
        all_headers = {"content-type": "application/json", **(headers or {})}
        if token:
            all_headers["Authorization"] = f"Bearer {token}"
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(  # noqa: S310  (URL is the stack under test)
            self.base + path, data=data, method=method, headers=all_headers
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
                raw = response.read()
                return response.status, json.loads(raw) if raw else {}, dict(response.headers)
        except urllib.error.HTTPError as error:
            raw = error.read()
            try:
                parsed = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                parsed = {"raw": raw.decode(errors="replace")}
            return error.code, parsed, dict(error.headers)


def check(condition: bool, message: str) -> None:
    if not condition:
        sys.exit(f"FAIL: {message}")
    print(f"ok   {message}")


def main(base: str) -> None:
    api = Client(base)

    status, body, headers = api.call("GET", "/v1/health")
    check(status == 200 and body == {"status": "ok"}, "health check through nginx")
    check(
        len(headers.get("X-Request-ID", headers.get("x-request-id", ""))) == 32,
        "nginx sets X-Request-ID",
    )
    check(api.call("GET", "/metrics")[0] == 404, "/metrics is not reachable from outside")

    credentials = {
        "email": f"smoke-{uuid.uuid4().hex[:8]}@example.com",
        "password": "a long smoke-test password",
    }
    check(api.call("POST", "/v1/auth/register", credentials)[0] == 201, "register")
    status, tokens, _ = api.call("POST", "/v1/auth/login", credentials)
    check(status == 200, "login")
    token = str(tokens["access_token"])

    snippet = {
        "title": "Smoke test",
        "code": "print('ok')",
        "language": "python",
        "visibility": "public",
    }
    status, created, _ = api.call("POST", "/v1/snippets", snippet, token)
    check(status == 201, "create snippet")
    views = [api.call("GET", f"/v1/snippets/{created['id']}")[1]["views"] for _ in range(3)]
    check(views == [1, 2, 3], "anonymous reads count views (Postgres + cache)")
    suggestions = api.call("GET", "/v1/search/suggest?q=smoke")[1]["suggestions"]
    check(
        {"text": "Smoke test", "kind": "title"} in suggestions,
        "autocomplete sees the new snippet (Redis version)",
    )

    status, started, _ = api.call("POST", "/v1/exports", token=token)
    check(status == 202, "export accepted")
    deadline = time.monotonic() + 60
    job: Json = {}
    while time.monotonic() < deadline:
        job = api.call("GET", str(started["status_url"]), token=token)[1]
        if job.get("status") in {"succeeded", "failed"}:
            break
        time.sleep(0.5)
    check(
        job.get("status") == "succeeded",
        f"export completed by the worker (last state: {job.get('status')})",
    )

    status, link, _ = api.call(
        "POST", f"/v1/snippets/{created['id']}/share-links", {"ttl_hours": 1}, token
    )
    check(
        status == 201 and api.call("GET", str(link["url"]))[0] == 200,
        "share link readable anonymously",
    )
    print("smoke test passed")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8080")
