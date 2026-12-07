"""The application shell: request IDs and security headers on every response (no database needed)."""

from __future__ import annotations

import base64
import os
import secrets
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry
from prometheus_client.parser import text_string_to_metric_families

from almanac.api.app import create_app
from almanac.api.routes.health import _QueueCollector, request_metrics
from almanac.cli import prepare_multiprocess_metrics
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


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "_env_file": None,
        "environment": "test",
        "database_url": "postgresql+psycopg://u:p@127.0.0.1:1/x",
        "secret_key": secrets.token_hex(32),
        "encryption_key": base64.b64encode(secrets.token_bytes(32)).decode(),
        "allowed_hosts": ["testserver"],
        "cookie_secure": True,
        "log_json": False,
        "log_level": "WARNING",
    }
    return Settings(**(values | overrides))


@pytest.fixture(autouse=True)
def _no_almanac_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.startswith("ALMANAC_"):
            monkeypatch.delenv(name)


@pytest.fixture
def app() -> FastAPI:
    app = create_app(_settings())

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


def _envelope(response: httpx.Response, code: str, request_id: str) -> dict[str, object]:
    body = response.json()
    assert set(body) == {"error"}, body
    assert set(body["error"]) == {"code", "message", "details", "request_id"}, body
    assert body["error"]["code"] == code
    assert body["error"]["request_id"] == request_id == response.headers["x-request-id"]
    return body["error"]


def test_unknown_routes_get_the_error_envelope(app: FastAPI) -> None:
    response = TestClient(app).get("/api/v1/nope", headers={"X-Request-ID": "req-0123456789"})
    assert response.status_code == 404
    _envelope(response, "not_found", "req-0123456789")


def test_wrong_methods_get_the_error_envelope_and_allow_header(app: FastAPI) -> None:
    response = TestClient(app).put("/api/v1/auth/session", headers={"X-Request-ID": "req-0123456789"})
    assert response.status_code == 405
    _envelope(response, "method_not_allowed", "req-0123456789")
    assert "GET" in response.headers["allow"]


def test_unknown_api_routes_behind_the_spa_get_the_error_envelope(tmp_path: Path) -> None:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><title>Almanac</title>")
    spa = create_app(_settings(frontend_dist=tmp_path))
    client = TestClient(spa)
    response = client.get("/api/v1/nope", headers={"X-Request-ID": "req-0123456789"})
    assert response.status_code == 404
    _envelope(response, "not_found", "req-0123456789")
    assert client.get("/o/acme/settings/billing").text.startswith("<!doctype html>")


_SERVE_REQUESTS = """
import base64, secrets, sys
from fastapi.testclient import TestClient
from almanac.api.app import create_app
from almanac.config import Settings

settings = Settings(
    _env_file=None,
    environment="test",
    database_url="postgresql+psycopg://u:p@127.0.0.1:1/x",
    secret_key=secrets.token_hex(32),
    encryption_key=base64.b64encode(secrets.token_bytes(32)).decode(),
    allowed_hosts=["testserver"],
    log_json=False,
    log_level="WARNING",
)
client = TestClient(create_app(settings))
for _ in range(int(sys.argv[1])):
    assert client.get("/healthz").status_code == 200
"""


def test_request_metrics_add_up_across_api_processes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two uvicorn processes in one container: a scrape must count the requests of both."""
    (tmp_path / "stale.db").write_bytes(b"left by an earlier start")
    monkeypatch.setenv("PROMETHEUS_MULTIPROC_DIR", str(tmp_path))
    assert prepare_multiprocess_metrics() == tmp_path
    assert not list(tmp_path.glob("*.db"))
    for requests in (2, 3):  # one interpreter per API process, as uvicorn starts them
        subprocess.run(  # noqa: S603 - this interpreter running the script above
            [sys.executable, "-c", _SERVE_REQUESTS, str(requests)], check=True, timeout=120
        )
    exposition = request_metrics().decode()
    families = {family.name: family for family in text_string_to_metric_families(exposition)}
    healthz = [
        sample.value
        for sample in families["almanac_http_requests"].samples
        if sample.name == "almanac_http_requests_total" and sample.labels.get("route") == "/healthz"
    ]
    assert healthz == [5.0]


def test_job_queue_gauges_are_plain_metric_families() -> None:
    registry = CollectorRegistry()
    registry.register(_QueueCollector([("queued", 3, 42.0), ("dead", 1, 0)]))
    assert registry.get_sample_value("almanac_jobs", {"status": "queued"}) == 3
    assert registry.get_sample_value("almanac_jobs", {"status": "running"}) == 0
    assert registry.get_sample_value("almanac_jobs", {"status": "dead"}) == 1
    assert registry.get_sample_value("almanac_jobs_oldest_queued_seconds") == 42.0


def test_the_api_reports_the_package_version(app: FastAPI) -> None:
    assert app.version == version("almanac")
