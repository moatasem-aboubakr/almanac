"""Tenant isolation, checked at the database (row-level security) and through the API."""

from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError, ProgrammingError

from almanac.db.session import DbContext, session_scope
from tests.api.helpers import create_org, new_browser, signup
from tests.conftest import Database

pytestmark = pytest.mark.db


def _org_ids(admin_engine: Engine) -> dict[str, uuid.UUID]:
    with admin_engine.connect() as connection:  # type: ignore[attr-defined]
        return {slug: oid for oid, slug in connection.execute(text("SELECT id, slug FROM organizations"))}


def _seed_skus(admin_engine: Engine, org_ids: dict[str, uuid.UUID]) -> None:
    with admin_engine.begin() as connection:  # type: ignore[attr-defined]
        for slug, org_id in org_ids.items():
            connection.execute(
                text(
                    "INSERT INTO skus (id, org_id, code, on_hand, on_order, moq, pack_size, is_active) "
                    "VALUES (:id, :org, :code, 0, 0, 0, 1, true)"
                ),
                {"id": uuid.uuid4(), "org": org_id, "code": f"{slug}-sku"},
            )


def test_row_level_security_hides_other_tenants(app: FastAPI, admin_engine: Engine) -> None:
    alice = signup(new_browser(app), "alice@example.com")
    bob = signup(new_browser(app), "bob@example.com")
    create_org(alice, "Alpha Goods")
    create_org(bob, "Beta Supplies")
    org_ids = _org_ids(admin_engine)
    _seed_skus(admin_engine, org_ids)
    alpha, beta = org_ids["alpha-goods"], org_ids["beta-supplies"]

    with session_scope(DbContext()) as db:
        assert db.execute(text("SELECT count(*) FROM skus")).scalar() == 0
        assert db.execute(text("SELECT count(*) FROM organizations")).scalar() == 0
    with session_scope(DbContext(org_id=alpha)) as db:
        codes = db.execute(text("SELECT code FROM skus")).scalars().all()
        assert codes == ["alpha-goods-sku"]
        # Even an explicit filter for the other tenant returns nothing.
        assert db.execute(text("SELECT count(*) FROM skus WHERE org_id = :b"), {"b": beta}).scalar() == 0


def test_row_level_security_rejects_writes_into_another_tenant(app: FastAPI, admin_engine: Engine) -> None:
    alice = signup(new_browser(app), "alice@example.com")
    bob = signup(new_browser(app), "bob@example.com")
    create_org(alice, "Alpha Goods")
    create_org(bob, "Beta Supplies")
    org_ids = _org_ids(admin_engine)
    _seed_skus(admin_engine, org_ids)
    alpha, beta = org_ids["alpha-goods"], org_ids["beta-supplies"]

    with (
        pytest.raises(ProgrammingError, match="row-level security"),
        session_scope(DbContext(org_id=alpha)) as db,
    ):
        db.execute(
            text(
                "INSERT INTO skus (id, org_id, code, on_hand, on_order, moq, pack_size, is_active) "
                "VALUES (:id, :org, 'smuggled', 0, 0, 0, 1, true)"
            ),
            {"id": uuid.uuid4(), "org": beta},
        )
    with session_scope(DbContext(org_id=alpha)) as db:
        updated = db.execute(text("UPDATE skus SET on_hand = 99 WHERE org_id = :b"), {"b": beta}).rowcount
        deleted = db.execute(text("DELETE FROM skus WHERE org_id = :b"), {"b": beta}).rowcount
    assert updated == 0
    assert deleted == 0
    with admin_engine.connect() as connection:  # type: ignore[attr-defined]
        assert (
            connection.execute(text("SELECT on_hand FROM skus WHERE org_id = :b"), {"b": beta}).scalar() == 0
        )


def test_application_role_cannot_bypass_policies(configured: Database) -> None:
    engine = create_engine(configured.app_url)
    with engine.connect() as connection:
        flags = connection.execute(
            text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
        ).one()
        assert tuple(flags) == (False, False)
        with pytest.raises(DBAPIError):
            connection.execute(text("ALTER TABLE skus DISABLE ROW LEVEL SECURITY"))
    engine.dispose()


def test_audit_log_is_append_only_for_the_application(app: FastAPI, configured: Database) -> None:
    signup(new_browser(app), "carol@example.com")
    engine = create_engine(configured.app_url)
    for statement in ("UPDATE audit_events SET action = 'x'", "DELETE FROM audit_events"):
        with engine.connect() as connection, pytest.raises(ProgrammingError, match="permission denied"):
            connection.execute(text(statement))
    engine.dispose()


def test_api_hides_other_organizations(app: FastAPI) -> None:
    alice = signup(new_browser(app), "alice@example.com")
    mallory = signup(new_browser(app), "mallory@example.com")
    slug = create_org(alice, "Alpha Goods")
    create_org(mallory, "Mallory Ltd")
    for method, url, body in (
        ("get", f"/api/v1/orgs/{slug}", None),
        ("get", f"/api/v1/orgs/{slug}/members", None),
        ("patch", f"/api/v1/orgs/{slug}", {"name": "Owned"}),
        ("post", f"/api/v1/orgs/{slug}/invitations", {"email": "x@example.com", "role": "viewer"}),
        ("post", f"/api/v1/orgs/{slug}/api-keys", {"name": "steal", "scope": "write"}),
        ("post", f"/api/v1/orgs/{slug}/delete", {"confirm_slug": slug}),
    ):
        call = getattr(mallory, method)
        response = call(url, json=body) if body is not None else call(url)
        assert response.status_code == 404, (method, url, response.text)
    assert alice.get(f"/api/v1/orgs/{slug}").json()["name"] == "Alpha Goods"


def test_api_key_is_confined_to_its_organization(app: FastAPI) -> None:
    alice = signup(new_browser(app), "alice@example.com")
    bob = signup(new_browser(app), "bob@example.com")
    alpha = create_org(alice, "Alpha Goods")
    beta = create_org(bob, "Beta Supplies")
    secret = alice.post(f"/api/v1/orgs/{alpha}/api-keys", json={"name": "etl", "scope": "read"}).json()[
        "secret"
    ]
    machine = new_browser(app).client
    headers = {"Authorization": f"Bearer {secret}"}
    assert machine.get(f"/api/v1/orgs/{alpha}", headers=headers).status_code == 200
    assert machine.get(f"/api/v1/orgs/{beta}", headers=headers).status_code == 404
    assert machine.get("/api/v1/auth/session", headers=headers).status_code == 401
    assert machine.patch(f"/api/v1/orgs/{alpha}", json={"name": "x"}, headers=headers).status_code == 403
