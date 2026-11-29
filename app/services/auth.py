"""Accounts and sessions: registration, login, token refresh with rotation, logout.

Refresh tokens are rotated: every refresh revokes the token used and issues a
new pair. Presenting an already-revoked refresh token means it was copied
(someone is replaying a stolen token, or the real client is), so every refresh
token of that user is revoked and they must log in again.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import structlog
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AuthenticationError, ConflictError
from app.core.metrics import AUTH_EVENTS
from app.core.security import PasswordHasher, Tokens
from app.db.models import RefreshToken, User

log = structlog.get_logger(__name__)

INVALID_CREDENTIALS = "Invalid email or password"
INVALID_REFRESH_TOKEN = "Invalid or expired refresh token"  # noqa: S105  (error message)


@dataclass(frozen=True, slots=True)
class TokenPair:
    access_token: str
    refresh_token: str
    expires_in: int
    """Seconds until the access token expires."""


async def register_user(
    session: AsyncSession, hasher: PasswordHasher, *, email: str, password: str
) -> User:
    """Create an account.

    Args:
        session: Database session; committed on success.
        hasher: Password hasher.
        email: Already validated; stored lowercased.
        password: Plain-text password; only its argon2id hash is stored.

    Returns:
        The new user.

    Raises:
        ConflictError: If an account with this email exists. Detected by the
            unique constraint, so two simultaneous registrations can't both win.
    """
    user = User(email=email.lower(), password_hash=await hasher.hash(password))
    session.add(user)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        if "uq_users_email" in str(exc.orig):
            raise ConflictError("An account with this email already exists") from exc
        raise
    AUTH_EVENTS.labels("registered").inc()
    log.info("user_registered", user_id=str(user.id))
    return user


async def authenticate(
    session: AsyncSession, hasher: PasswordHasher, *, email: str, password: str
) -> User:
    """Check an email and password.

    Unknown email and wrong password fail identically, in the same time, with
    the same message, so login can't be used to discover which emails exist.
    If the stored hash uses outdated cost parameters, it is upgraded.

    Raises:
        AuthenticationError: If the credentials are wrong.
    """
    user = await session.scalar(select(User).where(User.email == email.lower()))
    if user is None:
        await hasher.burn_verification_time(password)
    elif await hasher.verify(user.password_hash, password):
        if hasher.needs_rehash(user.password_hash):
            user.password_hash = await hasher.hash(password)
            await session.commit()
        AUTH_EVENTS.labels("login_succeeded").inc()
        return user

    AUTH_EVENTS.labels("login_failed").inc()
    log.info("login_failed")  # no email: logs must not become a list of attempted accounts
    raise AuthenticationError(INVALID_CREDENTIALS)


async def issue_token_pair(session: AsyncSession, tokens: Tokens, user_id: uuid.UUID) -> TokenPair:
    """Issue an access token and a refresh token, recording the refresh token.

    Returns:
        Both tokens and the access token's lifetime.
    """
    now = datetime.now(UTC)
    access = tokens.issue(user_id, "access", now)
    refresh = tokens.issue(user_id, "refresh", now)
    session.add(RefreshToken(jti=refresh.token_id, user_id=user_id, expires_at=refresh.expires_at))
    await session.commit()
    return TokenPair(
        access_token=access.token,
        refresh_token=refresh.token,
        expires_in=int(tokens.access_ttl.total_seconds()),
    )


async def rotate_refresh_token(
    session: AsyncSession, tokens: Tokens, refresh_token: str
) -> TokenPair:
    """Exchange a refresh token for a new pair, revoking the old one.

    Revocation is one conditional UPDATE (``... WHERE revoked_at IS NULL``), so
    if the same token is presented twice at once, exactly one request wins.

    Raises:
        AuthenticationError: If the token is invalid, expired, revoked, or
            unknown. A revoked token additionally revokes all of the user's
            refresh tokens.
    """
    claims = tokens.decode(refresh_token, expected_type="refresh")
    now = datetime.now(UTC)
    user_id = await session.scalar(
        update(RefreshToken)
        .where(
            RefreshToken.jti == claims.token_id,
            RefreshToken.revoked_at.is_(None),
            RefreshToken.expires_at > now,
        )
        .values(revoked_at=now)
        .returning(RefreshToken.user_id)
    )
    if user_id is None:
        await _handle_unusable_refresh_token(session, claims.token_id, now)
        raise AuthenticationError(INVALID_REFRESH_TOKEN)

    pair = await issue_token_pair(session, tokens, user_id)  # commits the revocation too
    AUTH_EVENTS.labels("token_refreshed").inc()
    return pair


async def revoke_refresh_token(session: AsyncSession, tokens: Tokens, refresh_token: str) -> None:
    """Log out: revoke one refresh token. Revoking an already-revoked token is a no-op.

    Access tokens are stateless and stay valid until they expire (15 minutes).

    Raises:
        AuthenticationError: If the token isn't a valid refresh token.
    """
    claims = tokens.decode(refresh_token, expected_type="refresh")
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.jti == claims.token_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )
    await session.commit()
    AUTH_EVENTS.labels("logged_out").inc()


async def get_user(session: AsyncSession, user_id: uuid.UUID) -> User | None:
    """Look up a user by ID.

    Returns:
        The user, or None if the account no longer exists.
    """
    return await session.get(User, user_id)


async def _handle_unusable_refresh_token(
    session: AsyncSession, token_id: uuid.UUID, now: datetime
) -> None:
    stored = await session.get(RefreshToken, token_id)
    if stored is None or stored.revoked_at is None:
        return  # unknown (e.g. account deleted) or simply expired: nothing to do
    # Already revoked: this token has been used before. Assume it was stolen.
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == stored.user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    await session.commit()
    AUTH_EVENTS.labels("refresh_reuse_detected").inc()
    log.warning("refresh_token_reuse_detected", user_id=str(stored.user_id))
