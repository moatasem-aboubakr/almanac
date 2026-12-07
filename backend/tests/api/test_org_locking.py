"""Count-then-write checks (last owner, plan limits, one run at a time) hold under concurrent requests.

Each test opens two transactions on separate connections, as two API requests would. The first performs
its change and keeps its transaction open; the second runs in a thread meanwhile. Without the
per-organization lock the second sees the old count and commits too; with it, the second waits for the
first to commit and then sees the new count.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from datetime import date

import pytest
from fastapi import FastAPI
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from almanac.db.models import User
from almanac.db.session import DbContext, get_sessionmaker, set_context
from almanac.errors import Conflict, PlanLimitExceeded
from almanac.services import access, api_keys, orgs, runs
from almanac.services.access import OrgAccess
from almanac.services.audit import Actor
from tests.api.helpers import Browser, create_org, last_email, new_browser, run_jobs, signup, token_from

pytestmark = pytest.mark.db

_BLOCKED_SECONDS = 1.0


def _user_id(browser: Browser) -> uuid.UUID:
    return uuid.UUID(browser.get("/api/v1/auth/session").json()["user"]["id"])


def _user_session(user_id: uuid.UUID) -> tuple[Session, User]:
    db = get_sessionmaker()()
    set_context(db, DbContext(user_id=user_id))
    user = db.get(User, user_id)
    assert user is not None
    return db, user


def _org_session(user_id: uuid.UUID, slug: str) -> tuple[Session, OrgAccess]:
    db, user = _user_session(user_id)
    return db, access.resolve(db, slug, user=user, api_key=None, ip_address=None)


def _race(
    db1: Session, first: Callable[[], object], db2: Session, second: Callable[[], object]
) -> tuple[Exception | None, bool]:
    """Run ``first`` and keep its transaction open while ``second`` runs in another thread; then commit
    ``first``. Return the exception ``second`` raised (if any) and whether ``second`` had to wait for
    ``first`` to commit. Both sessions are closed afterwards."""
    outcome: dict[str, Exception] = {}

    def run_second() -> None:
        try:
            second()
            db2.commit()
        except Exception as exc:
            db2.rollback()
            outcome["error"] = exc

    try:
        first()
        db1.flush()
        thread = threading.Thread(target=run_second)
        thread.start()
        thread.join(timeout=_BLOCKED_SECONDS)
        waited = thread.is_alive()
        db1.commit()
        thread.join(timeout=30)
        assert not thread.is_alive()
    finally:
        db1.close()
        db2.close()
    return outcome.get("error"), waited


def _admin_count(admin_engine: Engine, sql: str) -> int:
    with admin_engine.connect() as connection:
        return int(connection.execute(text(sql)).scalar_one())


def _two_owners(app: FastAPI) -> tuple[str, uuid.UUID, uuid.UUID]:
    a = signup(new_browser(app), "a@example.com")
    slug = create_org(a, "Race Shop")
    assert (
        a.post(
            f"/api/v1/orgs/{slug}/invitations", json={"email": "b@example.com", "role": "admin"}
        ).status_code
        == 201
    )
    run_jobs()
    token = token_from(last_email("b@example.com"))
    b = signup(new_browser(app), "b@example.com")
    assert b.post("/api/v1/invitations/accept", json={"token": token}).status_code == 200
    b_id = _user_id(b)
    assert a.patch(f"/api/v1/orgs/{slug}/members/{b_id}", json={"role": "owner"}).status_code == 204
    return slug, _user_id(a), b_id


def test_concurrent_owner_demotions_keep_one_owner(app: FastAPI, admin_engine: Engine) -> None:
    slug, a_id, b_id = _two_owners(app)
    db1, acc1 = _org_session(a_id, slug)
    db2, acc2 = _org_session(b_id, slug)
    error, waited = _race(
        db1,
        lambda: orgs.change_role(db1, acc1, a_id, "admin"),
        db2,
        lambda: orgs.change_role(db2, acc2, b_id, "admin"),
    )
    assert isinstance(error, Conflict)
    assert _admin_count(admin_engine, "SELECT count(*) FROM memberships WHERE role = 'owner'") == 1
    assert waited


def test_concurrent_owner_departures_keep_one_owner(app: FastAPI, admin_engine: Engine) -> None:
    slug, a_id, b_id = _two_owners(app)
    db1, acc1 = _org_session(a_id, slug)
    db2, acc2 = _org_session(b_id, slug)
    error, waited = _race(
        db1,
        lambda: orgs.remove_member(db1, acc1, a_id),
        db2,
        lambda: orgs.remove_member(db2, acc2, b_id),
    )
    assert isinstance(error, Conflict)
    assert _admin_count(admin_engine, "SELECT count(*) FROM memberships WHERE role = 'owner'") == 1
    assert waited


def test_concurrent_run_starts_queue_only_one_run(app: FastAPI, admin_engine: Engine) -> None:
    owner = signup(new_browser(app), "owner@example.com")
    slug = create_org(owner, "Runs Shop")
    with admin_engine.begin() as connection:
        org_id = connection.execute(
            text("SELECT id FROM organizations WHERE slug = :s"), {"s": slug}
        ).scalar_one()
        sku_id = uuid.uuid4()
        connection.execute(
            text(
                "INSERT INTO skus (id, org_id, code, on_hand, on_order, moq, pack_size, is_active)"
                " VALUES (:id, :org, 'A', 0, 0, 0, 1, true)"
            ),
            {"id": sku_id, "org": org_id},
        )
        connection.execute(
            text(
                "INSERT INTO demand_daily (org_id, sku_id, day, quantity, stockout) VALUES (:o, :s, :d, 1, false)"
            ),
            {"o": org_id, "s": sku_id, "d": date(2024, 1, 1)},
        )
        connection.execute(  # the completed sales upload that covers the demand (runs need its dates)
            text(
                "INSERT INTO uploads (id, org_id, kind, filename, content_sha256, size_bytes, storage_key,"
                " status, date_from, date_to) VALUES (:id, :o, 'sales', 's.csv', :sha, 1, 'x', 'completed',"
                " :f, :t)"
            ),
            {
                "id": uuid.uuid4(),
                "o": org_id,
                "sha": b"\0" * 32,
                "f": date(2024, 1, 1),
                "t": date(2024, 6, 30),
            },
        )
    uid = _user_id(owner)
    db1, acc1 = _org_session(uid, slug)
    db2, acc2 = _org_session(uid, slug)
    error, waited = _race(db1, lambda: runs.start(db1, acc1), db2, lambda: runs.start(db2, acc2))
    assert isinstance(error, Conflict)
    assert _admin_count(admin_engine, "SELECT count(*) FROM forecast_runs WHERE status = 'queued'") == 1
    assert waited


def test_concurrent_api_key_creation_respects_the_plan(app: FastAPI, admin_engine: Engine) -> None:
    owner = signup(new_browser(app), "owner@example.com")
    slug = create_org(owner, "Keys Shop")  # free plan: one API key
    uid = _user_id(owner)
    db1, acc1 = _org_session(uid, slug)
    db2, acc2 = _org_session(uid, slug)
    error, waited = _race(
        db1,
        lambda: api_keys.create(db1, acc1, name="k1", scope="read", expires_in_days=None),
        db2,
        lambda: api_keys.create(db2, acc2, name="k2", scope="read", expires_in_days=None),
    )
    assert isinstance(error, PlanLimitExceeded)
    assert _admin_count(admin_engine, "SELECT count(*) FROM api_keys WHERE revoked_at IS NULL") == 1
    assert waited


def test_concurrent_invitations_respect_the_member_limit(app: FastAPI, admin_engine: Engine) -> None:
    owner = signup(new_browser(app), "owner@example.com")
    slug = create_org(owner, "Members Shop")  # free plan: two members, one seat left
    uid = _user_id(owner)
    db1, acc1 = _org_session(uid, slug)
    db2, acc2 = _org_session(uid, slug)
    error, waited = _race(
        db1,
        lambda: orgs.invite(db1, acc1, email="x@example.com", role="viewer"),
        db2,
        lambda: orgs.invite(db2, acc2, email="y@example.com", role="viewer"),
    )
    assert isinstance(error, PlanLimitExceeded)
    assert _admin_count(admin_engine, "SELECT count(*) FROM invitations") == 1
    assert waited


def _team_with_invitations(
    app: FastAPI, admin_engine: Engine, emails: list[str]
) -> tuple[Browser, str, list[str]]:
    owner = signup(new_browser(app), "owner@example.com")
    slug = create_org(owner, "Seats Shop")
    with admin_engine.begin() as connection:
        connection.execute(text("UPDATE organizations SET plan = 'team' WHERE slug = :s"), {"s": slug})
    for email in emails:
        response = owner.post(f"/api/v1/orgs/{slug}/invitations", json={"email": email, "role": "viewer"})
        assert response.status_code == 201, response.text
    run_jobs()
    tokens = [token_from(last_email(email)) for email in emails]
    with admin_engine.begin() as connection:  # the subscription ends: back to two members
        connection.execute(text("UPDATE organizations SET plan = 'free' WHERE slug = :s"), {"s": slug})
    return owner, slug, tokens


def test_accepting_an_invitation_rechecks_the_member_limit(app: FastAPI, admin_engine: Engine) -> None:
    emails = ["m1@example.com", "m2@example.com"]
    owner, slug, tokens = _team_with_invitations(app, admin_engine, emails)
    first = signup(new_browser(app), emails[0])
    assert first.post("/api/v1/invitations/accept", json={"token": tokens[0]}).status_code == 200
    second = signup(new_browser(app), emails[1])
    refused = second.post("/api/v1/invitations/accept", json={"token": tokens[1]})
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "plan_limit"
    assert owner.get(f"/api/v1/orgs/{slug}").json()["usage"]["members"] == 2
    assert second.get(f"/api/v1/orgs/{slug}").status_code == 404


def test_concurrent_acceptances_respect_the_member_limit(app: FastAPI, admin_engine: Engine) -> None:
    emails = ["m1@example.com", "m2@example.com"]
    _, _, tokens = _team_with_invitations(app, admin_engine, emails)
    ids = [_user_id(signup(new_browser(app), email)) for email in emails]
    db1, user1 = _user_session(ids[0])
    db2, user2 = _user_session(ids[1])
    error, waited = _race(
        db1,
        lambda: orgs.accept_invitation(db1, user1, tokens[0], actor=Actor(user_id=ids[0])),
        db2,
        lambda: orgs.accept_invitation(db2, user2, tokens[1], actor=Actor(user_id=ids[1])),
    )
    assert isinstance(error, PlanLimitExceeded)
    assert _admin_count(admin_engine, "SELECT count(*) FROM memberships") == 2
    assert waited
