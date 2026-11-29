"""Application settings, loaded from environment variables."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["debug", "info", "warning", "error", "critical"]

# HS256 keys should be at least as long as the hash output: 256 bits.
JWT_SECRET_MIN_LENGTH = 32


class Settings(BaseSettings):
    """Every setting is read from a ``SNIPVAULT_``-prefixed env var (or ``.env``).

    Example: ``SNIPVAULT_LOG_LEVEL=debug`` sets ``log_level``.
    """

    model_config = SettingsConfigDict(
        env_prefix="SNIPVAULT_",
        env_file=".env",
        extra="ignore",
    )

    environment: Literal["dev", "test", "prod"] = "dev"
    log_level: LogLevel = "info"
    # JSON for machines (prod, log shipping); human-readable console output for dev.
    log_json: bool = True

    # Required, no default: contains a password. SecretStr keeps it out of reprs and logs.
    # Format: postgresql+asyncpg://user:password@host:port/dbname
    database_url: SecretStr
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_echo: bool = False

    # Required. May contain a password in production. Format: redis://[:password@]host:port/db
    redis_url: SecretStr
    # Redis is a cache here, never the source of truth: if it's slow or down,
    # requests fall back to Postgres after this timeout instead of hanging.
    redis_timeout_seconds: float = Field(default=0.5, gt=0)

    # Snippet cache: per-process LRU (tier 1) in front of Redis (tier 2).
    cache_l1_capacity: int = Field(default=1024, ge=1)
    cache_l1_ttl_seconds: float = Field(default=30, gt=0)
    cache_l2_ttl_seconds: int = Field(default=300, gt=0)

    # Autocomplete index: how often a process asks Redis whether public
    # snippets changed (0 = every request), and how often it rebuilds anyway
    # when Redis can't be reached.
    search_check_interval_seconds: float = Field(default=5, ge=0)
    search_fallback_rebuild_seconds: float = Field(default=60, gt=0)

    # Background jobs. Celery uses Redis (redis_url) as broker and result store.
    export_result_ttl_seconds: int = Field(default=3600, gt=0)
    # Port for the worker's own /metrics (it can't share the API's). 0 disables it.
    worker_metrics_port: int = Field(default=9101, ge=0, le=65535)

    # Required: signs every token. Generate with
    #   python -c "import secrets; print(secrets.token_urlsafe(48))"
    jwt_secret: SecretStr
    jwt_issuer: str = "snipvault"
    access_token_ttl_seconds: int = Field(default=15 * 60, gt=0)
    refresh_token_ttl_seconds: int = Field(default=7 * 24 * 3600, gt=0)

    # argon2id cost. Defaults are RFC 9106's recommended low-memory profile.
    # Tests lower them so each hash takes microseconds instead of ~50 ms.
    argon2_time_cost: int = Field(default=3, ge=1)
    argon2_memory_kib: int = Field(default=64 * 1024, ge=8)
    argon2_parallelism: int = Field(default=4, ge=1)

    @field_validator("jwt_secret")
    @classmethod
    def _jwt_secret_long_enough(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < JWT_SECRET_MIN_LENGTH:
            raise ValueError(f"must be at least {JWT_SECRET_MIN_LENGTH} characters")
        return value
