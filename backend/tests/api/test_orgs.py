from __future__ import annotations

import pytest
from fastapi import FastAPI
from sqlalchemy import Engine

from tests.api.helpers import Browser, create_org, last_email, new_browser, run_jobs, signup, token_from

pytestmark = pytest.mark.db


def _invite_and_join(app: FastAPI, owner: Browser, slug: str, email: str, role: str) -> Browser:
    response = owner.post(f"/api/v1/orgs/{slug}/invitations", json={"email": email, "role": role})
    assert response.status_code == 201, response.text
    run_jobs()
    token = token_from(last_email(email))
    member = signup(new_browser(app), email)
    accepted = member.post("/api/v1/invitations/accept", json={"token": token})
    assert accepted.status_code == 200, accepted.text
    return member


def _upgrade(admin_engine: object, slug: str, plan: str) -> None:
    from sqlalchemy import text

    with admin_engine.begin() as connection:  # type: ignore[attr-defined]
        connection.execute(text("UPDATE organizations SET plan = :p WHERE slug = :s"), {"p": plan, "s": slug})


def test_creator_becomes_owner_with_all_permissions(app: FastAPI) -> None:
    owner = signup(new_browser(app), "owner@example.com")
    slug = create_org(owner, "Corner Shop")
    org = owner.get(f"/api/v1/orgs/{slug}").json()
    assert org["role"] == "owner"
    assert "delete_org" in org["permissions"]
    assert org["usage"]["members"] == 1
    assert owner.get("/api/v1/auth/session").json()["organizations"][0]["slug"] == slug


def test_invitation_flow_and_roles(app: FastAPI, admin_engine: object) -> None:
    owner = signup(new_browser(app), "owner@example.com")
    slug = create_org(owner, "Corner Shop")
    _upgrade(admin_engine, slug, "team")
    viewer = _invite_and_join(app, owner, slug, "viewer@example.com", "viewer")
    assert viewer.get(f"/api/v1/orgs/{slug}").json()["role"] == "viewer"
    assert (
        viewer.post(
            f"/api/v1/orgs/{slug}/invitations", json={"email": "z@example.com", "role": "viewer"}
        ).status_code
        == 403
    )
    assert viewer.get(f"/api/v1/orgs/{slug}/audit").status_code == 403
    members = owner.get(f"/api/v1/orgs/{slug}/members").json()
    assert {m["email"] for m in members} == {"owner@example.com", "viewer@example.com"}


def test_invitation_cannot_be_used_by_another_account(app: FastAPI, admin_engine: object) -> None:
    owner = signup(new_browser(app), "owner@example.com")
    slug = create_org(owner, "Corner Shop")
    owner.post(f"/api/v1/orgs/{slug}/invitations", json={"email": "invitee@example.com", "role": "analyst"})
    run_jobs()
    token = token_from(last_email("invitee@example.com"))
    preview = new_browser(app).client.post("/api/v1/invitations/preview", json={"token": token})
    assert preview.status_code == 200
    assert preview.json()["org_name"] == "Corner Shop"
    intruder = signup(new_browser(app), "intruder@example.com")
    assert intruder.post("/api/v1/invitations/accept", json={"token": token}).status_code == 403
    assert intruder.get(f"/api/v1/orgs/{slug}").status_code == 404


def test_revoked_invitation_no_longer_works(app: FastAPI) -> None:
    owner = signup(new_browser(app), "owner@example.com")
    slug = create_org(owner, "Corner Shop")
    invitation = owner.post(
        f"/api/v1/orgs/{slug}/invitations", json={"email": "late@example.com", "role": "viewer"}
    )
    run_jobs()
    token = token_from(last_email("late@example.com"))
    assert owner.delete(f"/api/v1/orgs/{slug}/invitations/{invitation.json()['id']}").status_code == 204
    late = signup(new_browser(app), "late@example.com")
    assert late.post("/api/v1/invitations/accept", json={"token": token}).status_code == 404


def test_free_plan_member_limit_counts_pending_invitations(app: FastAPI) -> None:
    owner = signup(new_browser(app), "owner@example.com")
    slug = create_org(owner, "Corner Shop")
    first = owner.post(f"/api/v1/orgs/{slug}/invitations", json={"email": "a@example.com", "role": "viewer"})
    assert first.status_code == 201
    second = owner.post(f"/api/v1/orgs/{slug}/invitations", json={"email": "b@example.com", "role": "viewer"})
    assert second.status_code == 403
    assert second.json()["error"]["code"] == "plan_limit"


def test_only_owners_manage_privileged_roles_and_the_last_owner_stays(
    app: FastAPI, admin_engine: object
) -> None:
    owner = signup(new_browser(app), "owner@example.com")
    slug = create_org(owner, "Corner Shop")
    _upgrade(admin_engine, slug, "team")
    admin = _invite_and_join(app, owner, slug, "admin@example.com", "admin")
    analyst = _invite_and_join(app, owner, slug, "analyst@example.com", "analyst")
    members = {m["email"]: m["user_id"] for m in owner.get(f"/api/v1/orgs/{slug}/members").json()}

    assert (
        admin.patch(
            f"/api/v1/orgs/{slug}/members/{members['analyst@example.com']}", json={"role": "viewer"}
        ).status_code
        == 204
    )
    assert (
        admin.patch(
            f"/api/v1/orgs/{slug}/members/{members['analyst@example.com']}", json={"role": "admin"}
        ).status_code
        == 403
    )
    assert (
        admin.patch(
            f"/api/v1/orgs/{slug}/members/{members['owner@example.com']}", json={"role": "viewer"}
        ).status_code
        == 403
    )
    assert admin.delete(f"/api/v1/orgs/{slug}/members/{members['owner@example.com']}").status_code == 403
    assert (
        owner.patch(
            f"/api/v1/orgs/{slug}/members/{members['owner@example.com']}", json={"role": "admin"}
        ).status_code
        == 409
    )
    assert owner.delete(f"/api/v1/orgs/{slug}/members/{members['owner@example.com']}").status_code == 409
    assert analyst.delete(f"/api/v1/orgs/{slug}/members/{members['analyst@example.com']}").status_code == 204
    assert analyst.get(f"/api/v1/orgs/{slug}").status_code == 404


def test_api_keys_are_shown_once_and_can_be_revoked(app: FastAPI) -> None:
    owner = signup(new_browser(app), "owner@example.com")
    slug = create_org(owner, "Corner Shop")
    created = owner.post(f"/api/v1/orgs/{slug}/api-keys", json={"name": "Nightly sync", "scope": "write"})
    assert created.status_code == 201
    secret = created.json()["secret"]
    assert secret.startswith(f"alm_{created.json()['prefix']}_")
    listed = owner.get(f"/api/v1/orgs/{slug}/api-keys").json()
    assert "secret" not in listed[0]
    headers = {"Authorization": f"Bearer {secret}"}
    machine = new_browser(app).client
    assert machine.get(f"/api/v1/orgs/{slug}", headers=headers).status_code == 200
    assert owner.delete(f"/api/v1/orgs/{slug}/api-keys/{listed[0]['id']}").status_code == 204
    assert machine.get(f"/api/v1/orgs/{slug}", headers=headers).status_code == 401
    malformed = machine.get(f"/api/v1/orgs/{slug}", headers={"Authorization": "Bearer alm_x' OR 1=1 --"})
    assert malformed.status_code == 401


def test_free_plan_allows_one_api_key(app: FastAPI) -> None:
    owner = signup(new_browser(app), "owner@example.com")
    slug = create_org(owner, "Corner Shop")
    assert (
        owner.post(f"/api/v1/orgs/{slug}/api-keys", json={"name": "one", "scope": "read"}).status_code == 201
    )
    second = owner.post(f"/api/v1/orgs/{slug}/api-keys", json={"name": "two", "scope": "read"})
    assert second.status_code == 403
    assert second.json()["error"]["code"] == "plan_limit"


def test_settings_validation_and_audit_trail(app: FastAPI) -> None:
    owner = signup(new_browser(app), "owner@example.com")
    slug = create_org(owner, "Corner Shop")
    bad = owner.patch(f"/api/v1/orgs/{slug}", json={"default_service_level": 1.5})
    assert bad.status_code == 422
    good = owner.patch(
        f"/api/v1/orgs/{slug}", json={"default_service_level": 0.97, "default_lead_time_weeks": 3}
    )
    assert good.status_code == 200
    assert good.json()["default_service_level"] == pytest.approx(0.97)
    actions = [e["action"] for e in owner.get(f"/api/v1/orgs/{slug}/audit").json()]
    assert actions[:2] == ["org.settings_changed", "org.created"]


def test_organization_deletion_requires_owner_and_confirmation(app: FastAPI, admin_engine: object) -> None:
    owner = signup(new_browser(app), "owner@example.com")
    slug = create_org(owner, "Corner Shop")
    _upgrade(admin_engine, slug, "team")
    admin = _invite_and_join(app, owner, slug, "admin@example.com", "admin")
    assert admin.post(f"/api/v1/orgs/{slug}/delete", json={"confirm_slug": slug}).status_code == 403
    assert owner.post(f"/api/v1/orgs/{slug}/delete", json={"confirm_slug": "wrong"}).status_code == 422
    assert owner.post(f"/api/v1/orgs/{slug}/delete", json={"confirm_slug": slug}).status_code == 204
    assert owner.get(f"/api/v1/orgs/{slug}").status_code == 404
    assert admin.get("/api/v1/auth/session").json()["organizations"] == []


def test_organization_creation_is_rate_limited_per_user(app: FastAPI) -> None:
    owner = signup(new_browser(app), "owner@example.com")
    for i in range(5):
        create_org(owner, f"Shop {i}")
    limited = owner.post("/api/v1/orgs", json={"name": "One too many"})
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) > 0
    assert len(owner.get("/api/v1/auth/session").json()["organizations"]) == 5
    # The limit is per account.
    create_org(signup(new_browser(app), "other@example.com"), "Other Shop")


def test_one_account_owns_at_most_twenty_organizations(app: FastAPI, admin_engine: Engine) -> None:
    import uuid

    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from almanac.db.models import Membership, Organization

    owner = signup(new_browser(app), "owner@example.com")
    user_id = uuid.UUID(owner.get("/api/v1/auth/session").json()["user"]["id"])
    with Session(admin_engine) as db:
        for i in range(20):  # created over time, so the hourly limit does not apply
            org = Organization(id=uuid.uuid4(), name=f"Shop {i}", slug=f"shop-{i}")
            db.add(org)
            db.flush()
            db.add(Membership(org_id=org.id, user_id=user_id, role="owner"))
        db.commit()
    refused = owner.post("/api/v1/orgs", json={"name": "Twenty-first"})
    assert refused.status_code == 409
    assert "20 organizations" in refused.json()["error"]["message"]
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE memberships SET role = 'admin'"
                " WHERE org_id = (SELECT id FROM organizations WHERE slug = 'shop-0')"
            )
        )
    create_org(owner, "Twenty-first")
