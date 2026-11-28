"""Application settings, loaded from environment variables."""

from __future__ import annotations

from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["debug", "info", "warning", "error", "critical"]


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
