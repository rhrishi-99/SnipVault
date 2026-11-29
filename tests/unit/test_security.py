from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from pydantic import SecretStr, ValidationError

from app.core.errors import AuthenticationError
from app.core.security import JWT_ALGORITHM, PasswordHasher, Tokens
from tests.conftest import TEST_JWT_SECRET, make_settings

USER_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")


def make_tokens(secret: str = TEST_JWT_SECRET, issuer: str = "snipvault") -> Tokens:
    return Tokens(
        secret=secret,
        issuer=issuer,
        access_ttl=timedelta(minutes=15),
        refresh_ttl=timedelta(days=7),
    )


def cheap_hasher(time_cost: int = 1) -> PasswordHasher:
    return PasswordHasher(time_cost=time_cost, memory_kib=8, parallelism=1)


# ------------------------------------------------------------------ tokens


def test_access_token_round_trips() -> None:
    tokens = make_tokens()
    now = datetime.now(UTC)

    issued = tokens.issue(USER_ID, "access", now)
    claims = tokens.decode(issued.token, expected_type="access")

    assert claims.user_id == USER_ID
    assert claims.token_id == issued.token_id
    assert claims.token_type == "access"
    assert claims.expires_at == issued.expires_at.replace(microsecond=0)
    assert issued.expires_at - now == timedelta(minutes=15)


def test_refresh_token_lives_seven_days() -> None:
    now = datetime.now(UTC)

    issued = make_tokens().issue(USER_ID, "refresh", now)

    assert issued.expires_at - now == timedelta(days=7)


@pytest.mark.parametrize(("issued_as", "used_as"), [("refresh", "access"), ("access", "refresh")])
def test_token_types_are_not_interchangeable(issued_as: str, used_as: str) -> None:
    tokens = make_tokens()
    token = tokens.issue(USER_ID, issued_as, datetime.now(UTC)).token  # type: ignore[arg-type]

    with pytest.raises(AuthenticationError, match=used_as):
        tokens.decode(token, expected_type=used_as)  # type: ignore[arg-type]


def test_expired_token_is_rejected() -> None:
    tokens = make_tokens()
    token = tokens.issue(USER_ID, "access", datetime.now(UTC) - timedelta(hours=1)).token

    with pytest.raises(AuthenticationError):
        tokens.decode(token, expected_type="access")


@pytest.mark.parametrize(
    "decoder",
    [
        pytest.param(make_tokens(secret="another-secret-" + "y" * 40), id="wrong-secret"),
        pytest.param(make_tokens(issuer="someone-else"), id="wrong-issuer"),
    ],
)
def test_token_from_elsewhere_is_rejected(decoder: Tokens) -> None:
    token = make_tokens().issue(USER_ID, "access", datetime.now(UTC)).token

    with pytest.raises(AuthenticationError):
        decoder.decode(token, expected_type="access")


def _forge(
    payload: dict[str, object], algorithm: str = JWT_ALGORITHM, key: str = TEST_JWT_SECRET
) -> str:
    return jwt.encode(payload, key, algorithm=algorithm)


def _valid_payload() -> dict[str, object]:
    now = int(datetime.now(UTC).timestamp())
    return {
        "iss": "snipvault",
        "sub": str(USER_ID),
        "jti": str(uuid.uuid4()),
        "typ": "access",
        "iat": now,
        "exp": now + 60,
    }


@pytest.mark.parametrize("claim", ["exp", "iat", "iss", "sub", "jti", "typ"])
def test_token_missing_a_required_claim_is_rejected(claim: str) -> None:
    payload = _valid_payload()
    del payload[claim]

    with pytest.raises(AuthenticationError):
        make_tokens().decode(_forge(payload), expected_type="access")


@pytest.mark.parametrize("field", ["sub", "jti"])
def test_token_with_non_uuid_ids_is_rejected(field: str) -> None:
    payload = _valid_payload() | {field: "not-a-uuid"}

    with pytest.raises(AuthenticationError):
        make_tokens().decode(_forge(payload), expected_type="access")


def test_token_signed_with_another_algorithm_is_rejected() -> None:
    # Only HS256 is accepted, whatever the token's header claims.
    token = _forge(_valid_payload(), algorithm="HS384")

    with pytest.raises(AuthenticationError):
        make_tokens().decode(token, expected_type="access")


@pytest.mark.parametrize("garbage", ["", "not.a.jwt", "a.b.c", "x" * 500])
def test_garbage_is_rejected(garbage: str) -> None:
    with pytest.raises(AuthenticationError):
        make_tokens().decode(garbage, expected_type="access")


# ------------------------------------------------------------------ passwords


async def test_password_hash_is_argon2id_and_verifies() -> None:
    hasher = cheap_hasher()

    password_hash = await hasher.hash("correct horse battery staple")

    assert password_hash.startswith("$argon2id$")
    assert "correct horse" not in password_hash
    assert await hasher.verify(password_hash, "correct horse battery staple")
    assert not await hasher.verify(password_hash, "wrong password!")


async def test_same_password_hashes_differently_each_time() -> None:
    hasher = cheap_hasher()

    assert await hasher.hash("same password 1") != await hasher.hash("same password 1")


async def test_malformed_hash_fails_verification_instead_of_crashing() -> None:
    assert not await cheap_hasher().verify("not-an-argon2-hash", "anything at all")


async def test_needs_rehash_when_cost_parameters_change() -> None:
    old_hash = await cheap_hasher(time_cost=1).hash("a long password")

    assert not cheap_hasher(time_cost=1).needs_rehash(old_hash)
    assert cheap_hasher(time_cost=2).needs_rehash(old_hash)


async def test_burning_verification_time_never_succeeds_or_raises() -> None:
    hasher = cheap_hasher()

    await hasher.burn_verification_time("whatever")
    await hasher.burn_verification_time("reuses the cached dummy hash")


# ------------------------------------------------------------------ settings


def test_short_jwt_secret_is_rejected() -> None:
    with pytest.raises(ValidationError, match="at least 32 characters"):
        make_settings(jwt_secret=SecretStr("too-short"))


def test_secrets_are_masked_in_settings_repr() -> None:
    text = repr(make_settings())

    assert TEST_JWT_SECRET not in text
    assert "unused:unused" not in text
