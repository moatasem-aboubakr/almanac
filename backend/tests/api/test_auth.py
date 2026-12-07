from __future__ import annotations

import hashlib
import re
import threading
import time

import pyotp
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from almanac.mail import _console
from tests.api.helpers import PASSWORD, Browser, last_email, new_browser, run_jobs, signup, token_from

pytestmark = pytest.mark.db


def test_registration_verification_and_sign_in(app: FastAPI) -> None:
    browser = signup(new_browser(app), "ada@example.com", "Ada")
    session = browser.get("/api/v1/auth/session")
    assert session.status_code == 200
    body = session.json()
    assert body["user"]["email"] == "ada@example.com"
    assert body["user"]["mfa_enabled"] is False
    assert body["organizations"] == []


def test_sign_in_requires_verified_email(app: FastAPI) -> None:
    client = new_browser(app).client
    client.post(
        "/api/v1/auth/register", json={"email": "bo@example.com", "password": PASSWORD, "display_name": "Bo"}
    )
    response = client.post("/api/v1/auth/login", json={"email": "bo@example.com", "password": PASSWORD})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "email_not_verified"


def test_registration_does_not_reveal_existing_accounts(app: FastAPI) -> None:
    client = new_browser(app).client
    signup(new_browser(app), "cy@example.com")
    again = client.post(
        "/api/v1/auth/register", json={"email": "CY@example.com", "password": PASSWORD, "display_name": "x"}
    )
    fresh = client.post(
        "/api/v1/auth/register", json={"email": "new@example.com", "password": PASSWORD, "display_name": "x"}
    )
    assert again.status_code == fresh.status_code == 202
    assert again.json() == fresh.json()
    run_jobs()
    assert "already has one" in last_email("cy@example.com").text


def test_weak_password_is_rejected_with_reason(app: FastAPI) -> None:
    response = new_browser(app).client.post(
        "/api/v1/auth/register", json={"email": "d@example.com", "password": "short", "display_name": "D"}
    )
    assert response.status_code == 422
    assert "12 characters" in response.json()["error"]["message"]


def test_wrong_password_is_rejected_and_audited(app: FastAPI, admin_engine: Engine) -> None:
    signup(new_browser(app), "eve@example.com")
    response = new_browser(app).client.post(
        "/api/v1/auth/login", json={"email": "eve@example.com", "password": "wrong password here"}
    )
    assert response.status_code == 401
    unknown = new_browser(app).client.post(
        "/api/v1/auth/login", json={"email": "nobody@example.com", "password": "wrong password here"}
    )
    assert unknown.status_code == 401
    assert unknown.json()["error"]["message"] == response.json()["error"]["message"]
    with admin_engine.connect() as connection:  # type: ignore[attr-defined]
        failures = connection.execute(
            text("SELECT count(*) FROM audit_events WHERE action = 'login.failed'")
        ).scalar()
    assert failures == 2


def test_session_cookie_is_http_only_and_same_site(app: FastAPI) -> None:
    client = new_browser(app).client
    signup(new_browser(app), "f@example.com")
    response = client.post("/api/v1/auth/login", json={"email": "f@example.com", "password": PASSWORD})
    cookies = response.headers.get_list("set-cookie")
    session_cookie = next(c for c in cookies if c.startswith("almanac_session="))
    csrf_cookie = next(c for c in cookies if c.startswith("almanac_csrf="))
    assert "HttpOnly" in session_cookie
    assert "SameSite=lax" in session_cookie
    assert "HttpOnly" not in csrf_cookie


def test_writes_require_csrf_token(app: FastAPI) -> None:
    browser = signup(new_browser(app), "g@example.com")
    without = browser.client.post("/api/v1/orgs", json={"name": "Acme"})
    assert without.status_code == 403
    forged = browser.client.post("/api/v1/orgs", json={"name": "Acme"}, headers={"X-CSRF-Token": "0" * 64})
    assert forged.status_code == 403
    assert browser.post("/api/v1/orgs", json={"name": "Acme"}).status_code == 201


def test_logout_invalidates_the_session(app: FastAPI) -> None:
    browser = signup(new_browser(app), "h@example.com")
    assert browser.post("/api/v1/auth/logout").status_code == 204
    assert browser.get("/api/v1/auth/session").status_code == 401


def test_login_is_rate_limited_per_account(app: FastAPI) -> None:
    signup(new_browser(app), "i@example.com")  # its sign-in is the first of 10 attempts allowed per window
    client = new_browser(app).client
    statuses = [
        client.post(
            "/api/v1/auth/login", json={"email": "i@example.com", "password": "not the password"}
        ).status_code
        for _ in range(10)
    ]
    assert statuses[:9] == [401] * 9
    assert statuses[9] == 429
    blocked = client.post("/api/v1/auth/login", json={"email": "i@example.com", "password": PASSWORD})
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) > 0


def test_password_reset_signs_out_everywhere_and_is_single_use(app: FastAPI) -> None:
    browser = signup(new_browser(app), "j@example.com")
    anonymous = new_browser(app).client
    assert anonymous.post("/api/v1/auth/password/forgot", json={"email": "j@example.com"}).status_code == 202
    assert (
        anonymous.post("/api/v1/auth/password/forgot", json={"email": "ghost@example.com"}).status_code == 202
    )
    run_jobs()
    token = token_from(last_email("j@example.com"))
    new_password = "a completely different passphrase"
    reset = anonymous.post("/api/v1/auth/password/reset", json={"token": token, "password": new_password})
    assert reset.status_code == 200
    assert browser.get("/api/v1/auth/session").status_code == 401
    reuse = anonymous.post(
        "/api/v1/auth/password/reset", json={"token": token, "password": new_password + "!"}
    )
    assert reuse.status_code == 422
    fresh = new_browser(app)
    fresh.login("j@example.com", new_password)


def test_password_reset_verifies_an_unverified_account(app: FastAPI) -> None:
    client = new_browser(app).client
    client.post(
        "/api/v1/auth/register", json={"email": "k@example.com", "password": PASSWORD, "display_name": "K"}
    )
    client.post("/api/v1/auth/password/forgot", json={"email": "k@example.com"})
    run_jobs()
    reset_email = next(
        e for e in reversed(_console.outbox) if e.to == "k@example.com" and "Reset" in e.subject
    )
    client.post(
        "/api/v1/auth/password/reset",
        json={"token": token_from(reset_email), "password": "owner chooses this one"},
    )
    new_browser(app).login("k@example.com", "owner chooses this one")


def test_totp_enrolment_and_sign_in_with_second_factor(app: FastAPI) -> None:
    browser = signup(new_browser(app), "m@example.com")
    setup = browser.post("/api/v1/account/mfa/setup")
    assert setup.status_code == 200
    secret = setup.json()["secret"]
    wrong = browser.post("/api/v1/account/mfa/enable", json={"code": "000000"})
    assert wrong.status_code == 422
    enabled = browser.post("/api/v1/account/mfa/enable", json={"code": pyotp.TOTP(secret).now()})
    assert enabled.status_code == 200
    recovery_codes = enabled.json()["recovery_codes"]
    assert len(recovery_codes) == 10

    second = new_browser(app)
    response = second.client.post("/api/v1/auth/login", json={"email": "m@example.com", "password": PASSWORD})
    assert response.json()["mfa_required"] is True
    second.csrf = response.json()["csrf_token"]
    pre_mfa_cookie = second.client.cookies.get("almanac_session")
    assert second.get("/api/v1/auth/session").status_code == 401

    used = second.post("/api/v1/auth/login/mfa", json={"code": recovery_codes[0]})
    assert used.status_code == 200
    second.csrf = used.json()["csrf_token"]
    assert second.get("/api/v1/auth/session").status_code == 200
    assert second.client.cookies.get("almanac_session") != pre_mfa_cookie

    third = new_browser(app)
    response = third.client.post("/api/v1/auth/login", json={"email": "m@example.com", "password": PASSWORD})
    third.csrf = response.json()["csrf_token"]
    reused = third.post("/api/v1/auth/login/mfa", json={"code": recovery_codes[0]})
    assert reused.status_code == 401


def test_totp_code_cannot_be_replayed(app: FastAPI) -> None:
    browser = signup(new_browser(app), "n@example.com")
    secret = browser.post("/api/v1/account/mfa/setup").json()["secret"]
    totp = pyotp.TOTP(secret)
    # Enrol with the previous step's code so the current one is still unused.
    previous = totp.at(time.time() - 30)
    assert browser.post("/api/v1/account/mfa/enable", json={"code": previous}).status_code == 200
    first = new_browser(app)
    response = first.client.post("/api/v1/auth/login", json={"email": "n@example.com", "password": PASSWORD})
    first.csrf = response.json()["csrf_token"]
    code = totp.now()
    assert first.post("/api/v1/auth/login/mfa", json={"code": code}).status_code == 200
    second = new_browser(app)
    response = second.client.post("/api/v1/auth/login", json={"email": "n@example.com", "password": PASSWORD})
    second.csrf = response.json()["csrf_token"]
    assert second.post("/api/v1/auth/login/mfa", json={"code": code}).status_code == 401


def test_session_list_and_revocation(app: FastAPI) -> None:
    first = signup(new_browser(app), "o@example.com")
    second = new_browser(app)
    second.login("o@example.com")
    sessions = first.get("/api/v1/account/sessions").json()
    assert len(sessions) == 2
    other = next(s for s in sessions if not s["current"])
    assert first.delete(f"/api/v1/account/sessions/{other['id']}").status_code == 204
    assert second.get("/api/v1/auth/session").status_code == 401
    assert first.get("/api/v1/auth/session").status_code == 200


def test_account_deletion_removes_sole_member_organizations(app: FastAPI, admin_engine: Engine) -> None:
    browser = signup(new_browser(app), "p@example.com")
    browser.post("/api/v1/orgs", json={"name": "Solo Shop"})
    wrong = browser.post("/api/v1/account/delete", json={"password": "not my password"})
    assert wrong.status_code == 403
    assert browser.post("/api/v1/account/delete", json={"password": PASSWORD}).status_code == 204
    with admin_engine.connect() as connection:  # type: ignore[attr-defined]
        assert connection.execute(text("SELECT count(*) FROM users")).scalar() == 0
        assert connection.execute(text("SELECT count(*) FROM organizations")).scalar() == 0


def test_read_only_requests_keep_the_session_alive(app: FastAPI, admin_engine: Engine) -> None:
    browser = signup(new_browser(app), "q@example.com")
    with admin_engine.begin() as connection:  # type: ignore[attr-defined]
        connection.execute(text("UPDATE sessions SET last_seen_at = now() - interval '10 minutes'"))
    assert browser.get("/api/v1/account/sessions").status_code == 200
    with admin_engine.connect() as connection:  # type: ignore[attr-defined]
        age = connection.execute(
            text("SELECT extract(epoch FROM now() - last_seen_at) FROM sessions")
        ).scalar()
    assert age < 60


def test_idle_session_expires(app: FastAPI, admin_engine: Engine) -> None:
    browser = signup(new_browser(app), "r@example.com")
    with admin_engine.begin() as connection:  # type: ignore[attr-defined]
        connection.execute(text("UPDATE sessions SET last_seen_at = now() - interval '13 hours'"))
    assert browser.get("/api/v1/auth/session").status_code == 401
    with admin_engine.connect() as connection:  # type: ignore[attr-defined]
        assert connection.execute(text("SELECT count(*) FROM sessions")).scalar() == 0


def test_invalid_email_gets_a_readable_message(app: FastAPI) -> None:
    response = new_browser(app).client.post(
        "/api/v1/auth/register",
        json={"email": "someone@example.test", "password": PASSWORD, "display_name": "S"},
    )
    assert response.status_code == 422
    field = response.json()["error"]["details"]["fields"][0]
    assert field["field"] == "email"
    assert field["message"].startswith("Enter an email address")


# --- regression tests from the security review --------------------------------------------------

ATTACKER_PASSWORD = "attacker chosen passphrase 42"
OWNER_PASSWORD = "my own secret passphrase 7"


def _register(client: TestClient, email: str, password: str) -> None:
    response = client.post(
        "/api/v1/auth/register", json={"email": email, "password": password, "display_name": "Someone"}
    )
    assert response.status_code == 202, response.text


def _verify_link_token(email: str) -> str:
    run_jobs()
    message = next(e for e in reversed(_console.outbox) if e.to == email and "verify-email" in e.text)
    return token_from(message)


def test_verification_requires_the_current_password_so_a_pre_registered_account_is_not_hijacked(
    app: FastAPI,
) -> None:
    email = "victim@example.com"
    attacker = new_browser(app).client
    owner = new_browser(app).client
    _register(attacker, email, ATTACKER_PASSWORD)
    _register(owner, email, OWNER_PASSWORD)
    token = _verify_link_token(email)

    # The owner clicks the link and enters the password they chose; it is not the one on the account.
    wrong = owner.post("/api/v1/auth/verify-email", json={"token": token, "password": OWNER_PASSWORD})
    bad_token = owner.post("/api/v1/auth/verify-email", json={"token": "x" * 43, "password": OWNER_PASSWORD})
    assert wrong.status_code == bad_token.status_code == 422
    assert wrong.json()["error"]["message"] == bad_token.json()["error"]["message"]
    blocked = attacker.post("/api/v1/auth/login", json={"email": email, "password": ATTACKER_PASSWORD})
    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == "email_not_verified"

    # The verify page sends them to a password reset, which verifies the address with their password.
    owner.post("/api/v1/auth/password/forgot", json={"email": email})
    run_jobs()
    reset = owner.post(
        "/api/v1/auth/password/reset",
        json={"token": token_from(last_email(email)), "password": OWNER_PASSWORD},
    )
    assert reset.status_code == 200
    new_browser(app).login(email, OWNER_PASSWORD)
    after = attacker.post("/api/v1/auth/login", json={"email": email, "password": ATTACKER_PASSWORD})
    assert after.status_code == 401


def test_verification_with_a_mistyped_password_keeps_the_link_usable(app: FastAPI) -> None:
    client = new_browser(app).client
    _register(client, "typo@example.com", PASSWORD)
    token = _verify_link_token("typo@example.com")
    missing = client.post("/api/v1/auth/verify-email", json={"token": token})
    assert missing.status_code == 422
    wrong = client.post("/api/v1/auth/verify-email", json={"token": token, "password": "not the password"})
    assert wrong.status_code == 422
    right = client.post("/api/v1/auth/verify-email", json={"token": token, "password": PASSWORD})
    assert right.status_code == 200
    new_browser(app).login("typo@example.com")


def test_verification_attempts_are_rate_limited_per_link(app: FastAPI) -> None:
    client = new_browser(app).client
    _register(client, "guess@example.com", PASSWORD)
    token = _verify_link_token("guess@example.com")
    statuses = [
        client.post(
            "/api/v1/auth/verify-email", json={"token": token, "password": f"guess number {i:02d}"}
        ).status_code
        for i in range(5)
    ]
    assert statuses == [422] * 5
    blocked = client.post("/api/v1/auth/verify-email", json={"token": token, "password": PASSWORD})
    assert blocked.status_code == 429


def test_registering_a_taken_address_spends_the_same_password_hashing_work(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    from almanac.security import crypto

    signup(new_browser(app), "taken@example.com")
    _register(new_browser(app).client, "pending@example.com", PASSWORD)
    calls: list[str] = []
    real_hash = crypto.hash_password

    def counting_hash(password: str) -> str:
        calls.append(password)
        return real_hash(password)

    monkeypatch.setattr(crypto, "hash_password", counting_hash)
    client = new_browser(app).client
    for email in ("taken@example.com", "pending@example.com", "fresh@example.com"):
        _register(client, email, "another long passphrase")
    assert len(calls) == 3


def _wrong_code(secret: str) -> str:
    totp = pyotp.TOTP(secret)
    valid = {totp.at(time.time() + offset) for offset in (-60, -30, 0, 30, 60)}
    return next(c for c in (f"{n:06d}" for n in range(0, 1_000_000, 7919)) if c not in valid)


def _enable_mfa(browser: Browser) -> str:
    secret = str(browser.post("/api/v1/account/mfa/setup").json()["secret"])
    previous = pyotp.TOTP(secret).at(time.time() - 30)  # keep the current step unused
    enabled = browser.post("/api/v1/account/mfa/enable", json={"code": previous})
    assert enabled.status_code == 200, enabled.text
    return secret


def _pending_session(app: FastAPI, email: str) -> Browser:
    browser = new_browser(app)
    response = browser.client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    assert response.json()["mfa_required"] is True
    browser.csrf = response.json()["csrf_token"]
    return browser


def test_second_factor_attempts_are_limited_per_user_across_sessions(app: FastAPI) -> None:
    secret = _enable_mfa(signup(new_browser(app), "brute@example.com"))
    wrong = _wrong_code(secret)
    statuses = []
    for _ in range(3):  # each session stays under the per-session limit
        attacker = _pending_session(app, "brute@example.com")
        statuses += [
            attacker.post("/api/v1/auth/login/mfa", json={"code": wrong}).status_code for _ in range(4)
        ]
    assert statuses[:9] == [401] * 9  # enrolment used one of the 10 checks allowed per window
    assert statuses[9:] == [429, 429, 429]
    fresh = _pending_session(app, "brute@example.com")
    assert fresh.post("/api/v1/auth/login/mfa", json={"code": pyotp.TOTP(secret).now()}).status_code == 429


def test_pending_second_factor_session_expires_after_ten_minutes(app: FastAPI, admin_engine: Engine) -> None:
    secret = _enable_mfa(signup(new_browser(app), "slow@example.com"))
    pending = _pending_session(app, "slow@example.com")
    with admin_engine.begin() as connection:
        connection.execute(
            text("UPDATE sessions SET created_at = now() - interval '11 minutes' WHERE mfa_pending")
        )
    late = pending.post("/api/v1/auth/login/mfa", json={"code": pyotp.TOTP(secret).now()})
    assert late.status_code == 401
    with admin_engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM sessions WHERE mfa_pending")).scalar() == 0


def test_step_up_code_checks_share_the_per_user_limit(app: FastAPI) -> None:
    browser = signup(new_browser(app), "stepup@example.com")
    secret = str(browser.post("/api/v1/account/mfa/setup").json()["secret"])
    wrong = _wrong_code(secret)
    statuses = [
        browser.post("/api/v1/account/mfa/enable", json={"code": wrong}).status_code for _ in range(3)
    ]
    enabled = browser.post("/api/v1/account/mfa/enable", json={"code": pyotp.TOTP(secret).now()})
    assert enabled.status_code == 200
    statuses += [
        browser.post("/api/v1/account/mfa/recovery-codes", json={"code": wrong}).status_code for _ in range(3)
    ]
    statuses += [
        browser.post("/api/v1/account/mfa/disable", json={"password": PASSWORD, "code": wrong}).status_code
        for _ in range(3)
    ]
    assert statuses == [422] * 3 + [403] * 6
    assert browser.post("/api/v1/account/mfa/recovery-codes", json={"code": wrong}).status_code == 429
    disable = browser.post("/api/v1/account/mfa/disable", json={"password": PASSWORD, "code": wrong})
    assert disable.status_code == 429


def test_recovery_codes_have_60_bits_and_are_stored_keyed(app: FastAPI, admin_engine: Engine) -> None:
    browser = signup(new_browser(app), "codes@example.com")
    secret = str(browser.post("/api/v1/account/mfa/setup").json()["secret"])
    codes = browser.post("/api/v1/account/mfa/enable", json={"code": pyotp.TOTP(secret).now()}).json()[
        "recovery_codes"
    ]
    assert len(codes) == 10
    assert all(re.fullmatch(r"[a-z2-7]{4}-[a-z2-7]{4}-[a-z2-7]{4}", code) for code in codes)
    with admin_engine.connect() as connection:
        stored = {
            bytes(h) for h in connection.execute(text("SELECT code_hash FROM user_recovery_codes")).scalars()
        }
    assert len(stored) == 10
    unkeyed = {hashlib.sha256(code.replace("-", "").encode()).digest() for code in codes}
    assert not stored & unkeyed  # a database copy alone cannot check guesses

    pending = _pending_session(app, "codes@example.com")
    typed = codes[0].replace("-", " ").upper()
    assert pending.post("/api/v1/auth/login/mfa", json={"code": typed}).status_code == 200


def test_non_ascii_digits_in_a_code_are_a_failed_attempt_not_an_error(
    app: FastAPI, admin_engine: Engine
) -> None:
    _enable_mfa(signup(new_browser(app), "digits@example.com"))
    pending = _pending_session(app, "digits@example.com")
    pending.client = TestClient(
        app, base_url="http://testserver", raise_server_exceptions=False, cookies=pending.client.cookies
    )
    for code in ("١٢٣٤٥٦", "²³⁴⁵⁶⁷"):
        response = pending.post("/api/v1/auth/login/mfa", json={"code": code})
        assert response.status_code == 401, response.text
    with admin_engine.connect() as connection:
        failures = connection.execute(
            text("SELECT count(*) FROM audit_events WHERE action = 'login.mfa_failed'")
        ).scalar()
    assert failures == 2


def test_a_totp_code_is_accepted_once_even_by_concurrent_requests(app: FastAPI) -> None:
    from almanac.config import get_settings
    from almanac.db.session import DbContext, get_sessionmaker, set_context
    from almanac.errors import Unauthenticated
    from almanac.services import accounts
    from almanac.services.audit import Actor

    browser = signup(new_browser(app), "race@example.com")
    secret = str(browser.post("/api/v1/account/mfa/setup").json()["secret"])
    previous = pyotp.TOTP(secret).at(time.time() - 30)  # keep the current step unused
    assert browser.post("/api/v1/account/mfa/enable", json={"code": previous}).status_code == 200
    tokens = [_pending_session(app, "race@example.com").client.cookies["almanac_session"] for _ in range(2)]
    settings = get_settings()
    code = pyotp.TOTP(secret).now()
    maker = get_sessionmaker()
    first, second = maker(), maker()
    results: dict[str, bool] = {}

    def complete(name: str, index: int) -> None:
        db = (first, second)[index]
        found = accounts.authenticate_session(db, settings, tokens[index])
        assert found is not None
        row, user = found
        set_context(db, DbContext(user_id=user.id))
        db.execute(text("SET LOCAL lock_timeout = '10s'"))
        try:
            accounts.complete_mfa(db, settings, row, user, code, actor=Actor(user.id, None, None))
            results[name] = True
        except Unauthenticated:
            results[name] = False

    try:
        complete("first", 0)  # both requests read the user before either commits

        def complete_second() -> None:
            complete("second", 1)
            second.commit()

        thread = threading.Thread(target=complete_second)
        thread.start()
        thread.join(0.5)
        first.commit()
        thread.join(15)
        assert not thread.is_alive()
        assert results == {"first": True, "second": False}
    finally:
        first.close()
        second.close()
