"""Helpers that drive the API the way the web app does: cookies plus the CSRF header."""

from __future__ import annotations

import re
from dataclasses import dataclass

import pyotp
from fastapi.testclient import TestClient

from almanac.config import get_settings
from almanac.db.session import get_engine
from almanac.jobs.handlers import build_dead_hooks, build_handlers
from almanac.jobs.worker import Worker
from almanac.mail import Email, _console

PASSWORD = "correct horse battery staple"


def run_jobs(max_jobs: int = 50) -> int:
    """Run queued jobs until the queue is empty; return how many ran."""
    settings = get_settings()
    worker = Worker(
        get_engine(),
        build_handlers(settings),
        lease_seconds=60,
        poll_seconds=0.01,
        on_dead=build_dead_hooks(settings),
    )
    count = 0
    while count < max_jobs and worker.run_once():
        count += 1
    return count


def last_email(to: str) -> Email:
    for email in reversed(_console.outbox):
        if email.to == to:
            return email
    raise AssertionError(f"no email sent to {to}")


def token_from(email: Email) -> str:
    match = re.search(r"token=([A-Za-z0-9_-]+)", email.text)
    assert match, email.text
    return match.group(1)


@dataclass
class Browser:
    """A TestClient holding one user's cookies, sending the CSRF header on writes."""

    client: TestClient
    csrf: str = ""

    def _headers(self) -> dict[str, str]:
        return {"X-CSRF-Token": self.csrf} if self.csrf else {}

    def get(self, url: str, **kwargs: object):  # type: ignore[no-untyped-def]
        return self.client.get(url, **kwargs)  # type: ignore[arg-type]

    def post(self, url: str, **kwargs: object):  # type: ignore[no-untyped-def]
        return self.client.post(url, headers=self._headers(), **kwargs)  # type: ignore[arg-type]

    def patch(self, url: str, **kwargs: object):  # type: ignore[no-untyped-def]
        return self.client.patch(url, headers=self._headers(), **kwargs)  # type: ignore[arg-type]

    def delete(self, url: str, **kwargs: object):  # type: ignore[no-untyped-def]
        return self.client.delete(url, headers=self._headers(), **kwargs)  # type: ignore[arg-type]

    def login(self, email: str, password: str = PASSWORD, totp_secret: str | None = None) -> None:
        response = self.client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert response.status_code == 200, response.text
        self.csrf = response.json()["csrf_token"]
        if response.json()["mfa_required"]:
            assert totp_secret is not None
            response = self.post("/api/v1/auth/login/mfa", json={"code": pyotp.TOTP(totp_secret).now()})
            assert response.status_code == 200, response.text
            self.csrf = response.json()["csrf_token"]


def signup(browser: Browser, email: str, name: str = "Test User") -> Browser:
    """Register, verify the email through the sent link and sign this browser in."""
    response = browser.client.post(
        "/api/v1/auth/register", json={"email": email, "password": PASSWORD, "display_name": name}
    )
    assert response.status_code == 202, response.text
    run_jobs()
    token = token_from(last_email(email))
    verified = browser.client.post("/api/v1/auth/verify-email", json={"token": token, "password": PASSWORD})
    assert verified.status_code == 200, verified.text
    browser.login(email)
    return browser


def new_browser(app: object) -> Browser:
    return Browser(TestClient(app, base_url="http://testserver"))  # type: ignore[arg-type]


def create_org(browser: Browser, name: str) -> str:
    response = browser.post("/api/v1/orgs", json={"name": name})
    assert response.status_code == 201, response.text
    return str(response.json()["slug"])
