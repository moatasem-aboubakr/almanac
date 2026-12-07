"""Application settings, read from environment variables prefixed with ``ALMANAC_``.

Production refuses to start with settings that only make sense on a developer machine; see
:meth:`Settings.check_production`.
"""

from __future__ import annotations

import base64
import binascii
import ipaddress
import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["development", "test", "production"]

# Keys published in this repository (test fixtures, templates): anyone can read them, so production
# refuses them even though they are well-formed.
_PUBLISHED_KEYS = frozenset(
    {
        "test-secret-key-0123456789abcdefghijklmnop",
        base64.b64encode(b"k" * 32).decode(),
        "replace-with-a-generated-value",
    }
)


def _low_variety(value: str | bytes, *, min_distinct: int) -> bool:
    """Whether ``value`` is clearly not random: too few distinct symbols, or a short pattern repeated."""
    if len(set(value)) < min_distinct:
        return True
    length = len(value)
    return any(
        value == (value[:period] * (length // period + 1))[:length] for period in range(1, length // 2 + 1)
    )


def _is_loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ALMANAC_", env_file=".env", extra="ignore")

    # No default: a missing value must not silently skip the production checks.
    environment: Environment = Field(description="development, test or production")

    database_url: str = Field(description="SQLAlchemy URL for the application role (almanac_app)")
    database_pool_size: int = Field(default=10, ge=1, le=100)
    database_statement_timeout_ms: int = Field(default=15_000, ge=1_000)
    worker_statement_timeout_ms: int = Field(
        default=600_000,
        ge=1_000,
        description="Statement timeout of forecast reads and writes in the worker (whole organizations)",
    )

    secret_key: SecretStr = Field(description="At least 32 random bytes; signs CSRF tokens")
    encryption_key: SecretStr = Field(description="Base64 of 32 random bytes; encrypts TOTP secrets")

    public_url: str = "http://localhost:8000"
    allowed_hosts: list[str] = ["localhost", "127.0.0.1"]
    forwarded_allow_ips: str = Field(
        default="127.0.0.1",
        description="Comma-separated addresses or networks of the reverse proxy whose X-Forwarded-* "
        "headers almanac-api trusts",
    )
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
    smtp_implicit_tls: bool = Field(default=False, description="TLS from the first byte (SMTPS, port 465)")

    storage_dir: Path = Path("var/storage")
    max_upload_bytes: int = Field(default=50 * 1024 * 1024, ge=1024)

    stripe_secret_key: SecretStr | None = None
    stripe_webhook_secret: SecretStr | None = None
    stripe_price_team: str | None = None
    stripe_price_business: str | None = None

    metrics_token: SecretStr | None = None
    metrics_public: bool = Field(
        default=False, description="Allow /metrics without a token in production (private network only)"
    )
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

    @field_validator("forwarded_allow_ips")
    @classmethod
    def _forwarded_allow_ips_format(cls, value: str) -> str:
        # uvicorn treats an entry that is not an address as a literal that never matches, without an error;
        # a placeholder would silently make every client share the proxy's address.
        entries = [entry.strip() for entry in value.split(",")]
        for entry in entries:
            if entry == "*":
                continue
            try:
                ipaddress.ip_network(entry, strict=False)
            except ValueError as exc:
                raise ValueError(
                    f"forwarded_allow_ips must list IP addresses or networks, comma-separated, not {entry!r}"
                ) from exc
        return ",".join(entries)

    @model_validator(mode="after")
    def _one_smtp_tls_mode(self) -> Settings:
        if self.smtp_starttls and self.smtp_implicit_tls:
            raise ValueError("set smtp_starttls or smtp_implicit_tls, not both")
        return self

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
        secret_key = self.secret_key.get_secret_value()
        if (
            secret_key in _PUBLISHED_KEYS
            or "dev" in secret_key.lower()
            or _low_variety(secret_key, min_distinct=8)
        ):
            problems.append(
                "secret_key looks like a development, published or non-random value; generate one"
            )
        if self.encryption_key.get_secret_value() in _PUBLISHED_KEYS or _low_variety(
            self.encryption_key_bytes, min_distinct=16
        ):
            problems.append("encryption_key looks like a published or non-random value; generate one")
        problems += self._wildcard_problems()
        if not (self.smtp_starttls or self.smtp_implicit_tls) and not _is_loopback(self.smtp_host):
            problems.append(
                "smtp_starttls or smtp_implicit_tls must be true unless smtp_host is a loopback address"
            )
        if self.metrics_token is None and not self.metrics_public:
            problems.append(
                "metrics_token is required (or metrics_public=true when /metrics is reachable only from a "
                "private network)"
            )
        if self.stripe_secret_key and not self.stripe_webhook_secret:
            problems.append("stripe_webhook_secret is required when stripe_secret_key is set")
        if self.log_level == "DEBUG":
            problems.append("log_level must not be DEBUG")
        if problems:
            raise ValueError("unsafe production settings: " + "; ".join(problems))
        return self

    def _wildcard_problems(self) -> list[str]:
        problems: list[str] = []
        if "*" in self.allowed_hosts:
            problems.append("allowed_hosts must list the host names, not '*'")
        if "*" in self.forwarded_allow_ips.split(","):
            problems.append("forwarded_allow_ips must list the reverse proxy's address, not '*'")
        return problems

    @property
    def billing_enabled(self) -> bool:
        return self.stripe_secret_key is not None

    @property
    def encryption_key_bytes(self) -> bytes:
        return base64.b64decode(self.encryption_key.get_secret_value())


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def alembic_config_path() -> Path:
    """The ``alembic.ini`` of this release: ``ALMANAC_ALEMBIC_CONFIG`` in the image (an installed package
    has no source tree around it), otherwise the one in the source tree."""
    configured = os.environ.get("ALMANAC_ALEMBIC_CONFIG")
    return Path(configured) if configured else Path(__file__).resolve().parents[2] / "alembic.ini"
