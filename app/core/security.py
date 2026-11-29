"""Password hashing (argon2id) and JWT access/refresh tokens.

Both objects are built once per app by ``create_app`` and stored on
``app.state``; routes get them through dependencies in ``app/api/deps.py``.
"""

from __future__ import annotations

import asyncio
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

import jwt
from argon2 import PasswordHasher as Argon2
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.errors import AuthenticationError

TokenType = Literal["access", "refresh"]
JWT_ALGORITHM = "HS256"
_REQUIRED_CLAIMS = ["exp", "iat", "iss", "sub", "jti", "typ"]


class PasswordHasher:
    """argon2id hashing. Hashing is slow on purpose, so it runs in a worker thread."""

    def __init__(self, *, time_cost: int, memory_kib: int, parallelism: int) -> None:
        self._argon2 = Argon2(time_cost=time_cost, memory_cost=memory_kib, parallelism=parallelism)
        # Built now (once, at app startup), not on first use: building it lazily
        # would make the first unknown-email login measurably slower than the rest.
        self._dummy_hash = self._argon2.hash(secrets.token_urlsafe(16))

    async def hash(self, password: str) -> str:
        return await asyncio.to_thread(self._argon2.hash, password)

    async def verify(self, password_hash: str, password: str) -> bool:
        return await asyncio.to_thread(self._verify, password_hash, password)

    async def burn_verification_time(self, password: str) -> None:
        """Do the work of a real verification against a throwaway hash.

        Login calls this when the email is unknown, so "no such user" takes as
        long as "wrong password" and response times don't reveal which emails
        have accounts.
        """
        await self.verify(self._dummy_hash, password)

    def needs_rehash(self, password_hash: str) -> bool:
        """True if the hash was made with different cost parameters than today's."""
        return self._argon2.check_needs_rehash(password_hash)

    def _verify(self, password_hash: str, password: str) -> bool:
        try:
            return self._argon2.verify(password_hash, password)
        except (VerificationError, InvalidHashError):
            return False


@dataclass(frozen=True, slots=True)
class IssuedToken:
    token: str
    token_id: uuid.UUID
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class TokenClaims:
    user_id: uuid.UUID
    token_id: uuid.UUID
    token_type: TokenType
    expires_at: datetime


class Tokens:
    """Issues and verifies signed JWTs.

    Every token carries ``typ`` ("access" or "refresh"), and ``decode`` checks
    it, so a refresh token can never be used as an access token or vice versa.
    """

    def __init__(
        self, *, secret: str, issuer: str, access_ttl: timedelta, refresh_ttl: timedelta
    ) -> None:
        self._secret = secret
        self._issuer = issuer
        self.access_ttl = access_ttl
        self.refresh_ttl = refresh_ttl

    def issue(self, user_id: uuid.UUID, token_type: TokenType, now: datetime) -> IssuedToken:
        token_id = uuid.uuid4()
        ttl = self.access_ttl if token_type == "access" else self.refresh_ttl  # noqa: S105  (type name)
        expires_at = now + ttl
        payload = {
            "iss": self._issuer,
            "sub": str(user_id),
            "jti": str(token_id),
            "typ": token_type,
            "iat": int(now.timestamp()),
            "exp": int(expires_at.timestamp()),
        }
        token = jwt.encode(payload, self._secret, algorithm=JWT_ALGORITHM)
        return IssuedToken(token=token, token_id=token_id, expires_at=expires_at)

    def decode(self, token: str, *, expected_type: TokenType) -> TokenClaims:
        """Verify signature, expiry, issuer, and type.

        Raises:
            AuthenticationError: For any invalid token. The detail is the same
                whatever the reason, so it reveals nothing about the token.
        """
        invalid = AuthenticationError(f"Invalid or expired {expected_type} token")
        try:
            payload = jwt.decode(
                token,
                self._secret,
                algorithms=[JWT_ALGORITHM],  # never trust the token's own "alg" header
                issuer=self._issuer,
                options={"require": _REQUIRED_CLAIMS},
            )
            if payload["typ"] != expected_type:
                raise invalid
            return TokenClaims(
                user_id=uuid.UUID(payload["sub"]),
                token_id=uuid.UUID(payload["jti"]),
                token_type=expected_type,
                expires_at=datetime.fromtimestamp(payload["exp"], UTC),
            )
        except (jwt.PyJWTError, ValueError, TypeError) as exc:
            raise invalid from exc
