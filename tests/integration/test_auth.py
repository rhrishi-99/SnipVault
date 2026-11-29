"""Accounts and tokens, end to end through the API against a real Postgres."""

from __future__ import annotations

import httpx
import pytest
import structlog
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from structlog.testing import capture_logs

from app.core.config import Settings
from app.core.metrics import registry
from app.db.models import RefreshToken, User
from app.db.session import get_session
from app.main import create_app

EMAIL = "Ada@Example.com"
PASSWORD = "correct horse battery staple"


async def register(
    client: httpx.AsyncClient, email: str = EMAIL, password: str = PASSWORD
) -> httpx.Response:
    return await client.post("/v1/auth/register", json={"email": email, "password": password})


async def login(
    client: httpx.AsyncClient, email: str = EMAIL, password: str = PASSWORD
) -> httpx.Response:
    return await client.post("/v1/auth/login", json={"email": email, "password": password})


async def tokens_for_new_user(client: httpx.AsyncClient) -> dict[str, str]:
    await register(client)
    response = await login(client)
    assert response.status_code == 200
    body: dict[str, str] = response.json()
    return body


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def auth_event_count(event: str) -> float:
    return registry.get_sample_value("snipvault_auth_events_total", {"event": event}) or 0.0


# ------------------------------------------------------------------ register


async def test_register_creates_account_with_lowercased_email(
    db_client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    response = await register(db_client)

    assert response.status_code == 201
    body = response.json()
    assert body["email"] == "ada@example.com"
    assert set(body) == {"id", "email", "created_at"}
    stored = await db_session.scalar(select(User.password_hash))
    assert stored is not None
    assert stored.startswith("$argon2id$")


async def test_register_rejects_duplicate_email_case_insensitively(
    db_client: httpx.AsyncClient,
) -> None:
    await register(db_client)

    response = await register(db_client, email="ADA@example.COM")

    assert response.status_code == 409
    assert response.json()["detail"] == "An account with this email already exists"


@pytest.mark.parametrize(
    ("email", "password", "field"),
    [
        ("ada@example.com", "tiny-pw-7", "password"),
        ("ada@example.com", "x" * 129, "password"),
        ("not-an-email", PASSWORD, "email"),
    ],
)
async def test_register_validates_input_without_echoing_it(
    db_client: httpx.AsyncClient, email: str, password: str, field: str
) -> None:
    response = await register(db_client, email=email, password=password)

    assert response.status_code == 422
    assert [error["loc"] for error in response.json()["errors"]] == [["body", field]]
    assert password not in response.text


# ------------------------------------------------------------------ login


async def test_login_returns_bearer_token_pair(db_client: httpx.AsyncClient) -> None:
    body = await tokens_for_new_user(db_client)

    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 900
    assert body["access_token"] != body["refresh_token"]


@pytest.mark.parametrize(
    ("email", "password"),
    [(EMAIL, "wrong password entirely"), ("nobody@example.com", PASSWORD)],
    ids=["wrong-password", "unknown-email"],
)
async def test_failed_logins_are_indistinguishable(
    db_client: httpx.AsyncClient, email: str, password: str
) -> None:
    await register(db_client)
    before = auth_event_count("login_failed")

    response = await login(db_client, email=email, password=password)

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid email or password"
    assert response.headers["www-authenticate"] == "Bearer"
    assert auth_event_count("login_failed") == before + 1


async def test_login_is_rate_limited_per_client(db_client: httpx.AsyncClient) -> None:
    await register(db_client)

    statuses = [
        (await login(db_client, password="wrong password entirely")).status_code for _ in range(6)
    ]

    assert statuses == [401] * 5 + [429]


async def test_login_upgrades_hash_when_cost_parameters_change(
    db_client: httpx.AsyncClient, db_session: AsyncSession, db_settings: Settings
) -> None:
    await register(db_client)
    old_hash = await db_session.scalar(select(User.password_hash))

    stronger = create_app(db_settings.model_copy(update={"argon2_time_cost": 2}))
    stronger.dependency_overrides[get_session] = lambda: db_session
    transport = httpx.ASGITransport(app=stronger)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await login(client)).status_code == 200

    new_hash = await db_session.scalar(select(User.password_hash))
    assert new_hash != old_hash
    assert new_hash is not None
    assert ",t=2," in new_hash


# ------------------------------------------------------------------ current user


async def test_me_returns_the_authenticated_user(db_client: httpx.AsyncClient) -> None:
    tokens = await tokens_for_new_user(db_client)

    response = await db_client.get("/v1/users/me", headers=bearer(tokens["access_token"]))

    assert response.status_code == 200
    assert response.json()["email"] == "ada@example.com"


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({}, id="no-header"),
        pytest.param({"Authorization": "Basic YWRhOnB3"}, id="wrong-scheme"),
        pytest.param(bearer("garbage"), id="garbage-token"),
    ],
)
async def test_me_rejects_missing_or_invalid_credentials(
    db_client: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    response = await db_client.get("/v1/users/me", headers=headers)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


async def test_refresh_token_cannot_be_used_as_access_token(db_client: httpx.AsyncClient) -> None:
    tokens = await tokens_for_new_user(db_client)

    response = await db_client.get("/v1/users/me", headers=bearer(tokens["refresh_token"]))

    assert response.status_code == 401


async def test_access_token_stops_working_when_account_is_deleted(
    db_client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    tokens = await tokens_for_new_user(db_client)
    user = await db_session.scalar(select(User))
    await db_session.delete(user)
    await db_session.commit()

    response = await db_client.get("/v1/users/me", headers=bearer(tokens["access_token"]))

    assert response.status_code == 401


async def test_authenticated_request_logs_carry_user_id(db_client: httpx.AsyncClient) -> None:
    tokens = await tokens_for_new_user(db_client)

    with capture_logs(processors=[structlog.contextvars.merge_contextvars]) as logs:
        me = await db_client.get("/v1/users/me", headers=bearer(tokens["access_token"]))

    [access_log] = [entry for entry in logs if entry["event"] == "request"]
    assert access_log["user_id"] == me.json()["id"]


# ------------------------------------------------------------------ refresh and logout


async def refresh(client: httpx.AsyncClient, refresh_token: str) -> httpx.Response:
    return await client.post("/v1/auth/refresh", json={"refresh_token": refresh_token})


async def test_refresh_rotates_the_token_pair(db_client: httpx.AsyncClient) -> None:
    first = await tokens_for_new_user(db_client)

    response = await refresh(db_client, first["refresh_token"])

    assert response.status_code == 200
    second = response.json()
    assert second["refresh_token"] != first["refresh_token"]
    me = await db_client.get("/v1/users/me", headers=bearer(second["access_token"]))
    assert me.status_code == 200


async def test_reusing_a_refresh_token_revokes_the_whole_family(
    db_client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    first = await tokens_for_new_user(db_client)
    second = (await refresh(db_client, first["refresh_token"])).json()
    before = auth_event_count("refresh_reuse_detected")

    replay = await refresh(db_client, first["refresh_token"])  # e.g. an attacker's stolen copy

    assert replay.status_code == 401
    assert auth_event_count("refresh_reuse_detected") == before + 1
    # The legitimate client's newer token is revoked too: everyone must log in again.
    assert (await refresh(db_client, second["refresh_token"])).status_code == 401
    live = select(func.count()).select_from(RefreshToken).where(RefreshToken.revoked_at.is_(None))
    assert await db_session.scalar(live) == 0


async def test_logout_revokes_the_refresh_token_and_is_idempotent(
    db_client: httpx.AsyncClient,
) -> None:
    tokens = await tokens_for_new_user(db_client)
    body = {"refresh_token": tokens["refresh_token"]}

    first = await db_client.post("/v1/auth/logout", json=body)
    second = await db_client.post("/v1/auth/logout", json=body)

    assert (first.status_code, second.status_code) == (204, 204)
    assert (await refresh(db_client, tokens["refresh_token"])).status_code == 401


@pytest.mark.parametrize("endpoint", ["/v1/auth/refresh", "/v1/auth/logout"])
async def test_refresh_and_logout_reject_non_refresh_tokens(
    db_client: httpx.AsyncClient, endpoint: str
) -> None:
    tokens = await tokens_for_new_user(db_client)

    response = await db_client.post(endpoint, json={"refresh_token": tokens["access_token"]})

    assert response.status_code == 401


async def test_refresh_token_of_deleted_account_is_rejected(
    db_client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    tokens = await tokens_for_new_user(db_client)
    await db_session.delete(await db_session.scalar(select(User)))
    await db_session.commit()

    assert (await refresh(db_client, tokens["refresh_token"])).status_code == 401


def test_auth_routes_are_documented(db_app: FastAPI) -> None:
    paths = db_app.openapi()["paths"]

    assert {"/v1/auth/register", "/v1/auth/login", "/v1/auth/refresh", "/v1/auth/logout"} <= set(
        paths
    )
    assert "HTTPBearer" in db_app.openapi()["components"]["securitySchemes"]
