"""Application settings, read from environment variables prefixed with ``ALMANAC_``.

Production refuses to start with settings that only make sense on a developer machine; see
:meth:`Settings.check_production`.
"""

from __future__ import annotations

import base64
import binascii
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["development", "test", "production"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ALMANAC_", env_file=".env", extra="ignore")

    environment: Environment = "development"

    database_url: str = Field(description="SQLAlchemy URL for the application role (almanac_app)")
    database_admin_url: str | None = Field(
        default=None, description="URL of the role that owns the schema; used only for migrations"
    )
    database_pool_size: int = Field(default=10, ge=1, le=100)
    database_statement_timeout_ms: int = Field(default=15_000, ge=1_000)

    secret_key: SecretStr = Field(description="At least 32 random bytes; signs CSRF tokens")
    encryption_key: SecretStr = Field(description="Base64 of 32 random bytes; encrypts TOTP secrets")

    public_url: str = "http://localhost:8000"
    allowed_hosts: list[str] = ["localhost", "127.0.0.1"]
    cookie_secure: bool = True
    session_idle_minutes: int = Field(default=12 * 60, ge=5)
    session_absolute_days: int = Field(default=14, ge=1, le=90)

    mail_backend: Literal["smtp", "console"] = "smtp"
    mail_from: str = "Almanac <no-reply@localhost>"
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_starttls: bool = False

    storage_dir: Path = Path("var/storage")
    max_upload_bytes: int = Field(default=50 * 1024 * 1024, ge=1024)

    stripe_secret_key: SecretStr | None = None
    stripe_webhook_secret: SecretStr | None = None
    stripe_price_team: str | None = None
    stripe_price_business: str | None = None

    metrics_token: SecretStr | None = None
    frontend_dist: Path | None = None
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_json: bool = True

    worker_poll_seconds: float = Field(default=1.0, gt=0)
    job_lease_seconds: int = Field(default=300, ge=30)
    forecast_threads: int = Field(default=4, ge=1, le=64)

    @field_validator("secret_key")
    @classmethod
    def _secret_key_length(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < 32:
            raise ValueError("secret_key must be at least 32 characters")
        return value

    @field_validator("encryption_key")
    @classmethod
    def _encryption_key_format(cls, value: SecretStr) -> SecretStr:
        try:
            raw = base64.b64decode(value.get_secret_value(), validate=True)
        except binascii.Error as exc:
            raise ValueError("encryption_key must be base64") from exc
        if len(raw) != 32:
            raise ValueError("encryption_key must decode to 32 bytes")
        return value

    @model_validator(mode="after")
    def check_production(self) -> Settings:
        if self.environment != "production":
            return self
        problems = []
        if not self.cookie_secure:
            problems.append("cookie_secure must be true")
        if self.mail_backend != "smtp":
            problems.append("mail_backend must be smtp")
        if not self.public_url.startswith("https://"):
            problems.append("public_url must use https")
        if "dev" in self.secret_key.get_secret_value().lower():
            problems.append("secret_key looks like a development value")
        if self.stripe_secret_key and not self.stripe_webhook_secret:
            problems.append("stripe_webhook_secret is required when stripe_secret_key is set")
        if self.log_level == "DEBUG":
            problems.append("log_level must not be DEBUG")
        if problems:
            raise ValueError("unsafe production settings: " + "; ".join(problems))
        return self

    @property
    def billing_enabled(self) -> bool:
        return self.stripe_secret_key is not None

    @property
    def encryption_key_bytes(self) -> bytes:
        return base64.b64decode(self.encryption_key.get_secret_value())


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
