"""The application shell: request IDs and security headers on every response (no database needed)."""

from __future__ import annotations

import base64
import os
import secrets

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from almanac.api.app import create_app
from almanac.config import Settings

SECURITY_HEADERS = (
    "x-request-id",
    "x-content-type-options",
    "referrer-policy",
    "x-frame-options",
    "cross-origin-opener-policy",
    "permissions-policy",
    "content-security-policy",
    "strict-transport-security",
)


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    for name in list(os.environ):
        if name.startswith("ALMANAC_"):
            monkeypatch.delenv(name)
    settings = Settings(
        _env_file=None,
        environment="test",
        database_url="postgresql+psycopg://u:p@127.0.0.1:1/x",
        secret_key=secrets.token_hex(32),
        encryption_key=base64.b64encode(secrets.token_bytes(32)).decode(),
        allowed_hosts=["testserver"],
        cookie_secure=True,
        log_json=False,
        log_level="WARNING",
    )
    app = create_app(settings)

    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError("bug")

    return app


def test_unhandled_errors_get_the_security_headers_and_request_id(app: FastAPI) -> None:
    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/boom", headers={"X-Request-ID": "req-0123456789"})
    assert response.status_code == 500
    for header in SECURITY_HEADERS:
        assert header in response.headers, header
    assert response.headers["x-request-id"] == "req-0123456789"
    assert response.json() == {
        "error": {
            "code": "internal_error",
            "message": "Something went wrong on our side.",
            "details": {},
            "request_id": "req-0123456789",
        }
    }
    assert "bug" not in response.text


def test_unhandled_errors_still_reach_the_server(app: FastAPI) -> None:
    with pytest.raises(RuntimeError, match="bug"):
        TestClient(app).get("/boom")
