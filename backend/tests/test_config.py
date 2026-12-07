"""Settings validation, in particular what production refuses to start with (no database needed)."""

from __future__ import annotations

import base64
import os
import secrets
from typing import Any

import pytest
from pydantic import ValidationError

from almanac.config import Settings


@pytest.fixture(autouse=True)
def _no_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the values a test passes count: no ALMANAC_* variables (the API tests set some) and no .env."""
    for name in list(os.environ):
        if name.startswith("ALMANAC_"):
            monkeypatch.delenv(name)


def random_keys() -> dict[str, Any]:
    return {
        "secret_key": secrets.token_hex(32),
        "encryption_key": base64.b64encode(secrets.token_bytes(32)).decode(),
    }


def production(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "environment": "production",
        "database_url": "postgresql+psycopg://almanac_app:x@db:5432/almanac",
        "public_url": "https://almanac.example.com",
        "allowed_hosts": ["almanac.example.com"],
        "smtp_host": "smtp.example.com",
        "smtp_port": 587,
        "smtp_starttls": True,
        "metrics_token": secrets.token_urlsafe(32),
        **random_keys(),
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def problems(**overrides: Any) -> str:
    with pytest.raises(ValidationError) as caught:
        production(**overrides)
    return str(caught.value)


def test_secure_production_settings_are_accepted() -> None:
    settings = production()
    assert settings.environment == "production"
    assert production(smtp_starttls=False, smtp_implicit_tls=True, smtp_port=465).smtp_implicit_tls
    assert production(metrics_token=None, metrics_public=True).metrics_token is None
    assert production(smtp_starttls=False, smtp_host="127.0.0.1").smtp_starttls is False


def test_a_missing_environment_is_refused_instead_of_skipping_the_checks() -> None:
    with pytest.raises(ValidationError) as caught:
        Settings(
            _env_file=None,
            database_url="postgresql+psycopg://u:p@db/x",
            cookie_secure=False,
            mail_backend="console",
            public_url="http://x",
            **random_keys(),
        )
    assert "environment" in str(caught.value)


def test_production_requires_tls_for_smtp() -> None:
    assert "smtp_starttls" in problems(smtp_starttls=False)
    assert "smtp_starttls" in problems(smtp_starttls=False, smtp_username="user", smtp_password="pw")
    with pytest.raises(ValidationError, match="not both"):
        Settings(
            _env_file=None,
            environment="development",
            database_url="postgresql+psycopg://u:p@db/x",
            smtp_starttls=True,
            smtp_implicit_tls=True,
            **random_keys(),
        )


def test_production_requires_a_metrics_token_or_an_explicit_public_metrics_setting() -> None:
    assert "metrics_token" in problems(metrics_token=None)


def test_production_refuses_wildcard_allowed_hosts() -> None:
    assert "allowed_hosts" in problems(allowed_hosts=["*"])


@pytest.mark.parametrize(
    "secret_key",
    [
        "test-secret-key-0123456789abcdefghijklmnop",  # backend/tests/conftest.py
        "dev-" + secrets.token_hex(16),
        "k" * 40,
        "0123456789abcdef" * 4,
        "ab" * 20,
    ],
)
def test_production_refuses_published_and_low_variety_secret_keys(secret_key: str) -> None:
    assert "secret_key" in problems(secret_key=secret_key)


@pytest.mark.parametrize(
    "raw",
    [b"k" * 32, bytes(32), bytes(range(16)) * 2, b"0123456789abcdef0123456789abcdef"],
)
def test_production_refuses_published_and_low_variety_encryption_keys(raw: bytes) -> None:
    assert "encryption_key" in problems(encryption_key=base64.b64encode(raw).decode())


def test_test_keys_are_still_accepted_outside_production() -> None:
    settings = Settings(
        _env_file=None,
        environment="test",
        database_url="postgresql+psycopg://u:p@db/x",
        secret_key="test-secret-key-0123456789abcdefghijklmnop",
        encryption_key=base64.b64encode(b"k" * 32).decode(),
    )
    assert settings.environment == "test"


def test_forwarded_allow_ips_must_be_addresses_or_networks() -> None:
    # uvicorn would accept the placeholder as a literal that never matches, so every client would share
    # the proxy's address for per-IP limits and the audit log; the settings refuse it in every environment.
    for value in ("replace-with-the-proxy-address", "172.18.0.1,proxy", "", "300.1.1.1"):
        with pytest.raises(ValidationError, match="forwarded_allow_ips"):
            Settings(
                _env_file=None,
                environment="development",
                database_url="postgresql+psycopg://u:p@db/x",
                forwarded_allow_ips=value,
                **random_keys(),
            )
    assert production(forwarded_allow_ips="172.18.0.1").forwarded_allow_ips == "172.18.0.1"
    assert production(forwarded_allow_ips="10.0.0.0/8, ::1").forwarded_allow_ips == "10.0.0.0/8,::1"
    assert production().forwarded_allow_ips == "127.0.0.1"


def test_production_refuses_to_trust_forwarded_headers_from_anyone() -> None:
    assert "forwarded_allow_ips" in problems(forwarded_allow_ips="*")
    assert "forwarded_allow_ips" in problems(forwarded_allow_ips="172.18.0.1,*")


def test_forwarded_allow_ips_is_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALMANAC_FORWARDED_ALLOW_IPS", "replace-with-the-proxy-address")
    with pytest.raises(ValidationError, match="forwarded_allow_ips"):
        production()
