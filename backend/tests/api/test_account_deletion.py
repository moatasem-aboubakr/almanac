"""Deleting an account must never take a shared organization with it."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from sqlalchemy import Engine, text

from tests.api.helpers import (
    PASSWORD,
    Browser,
    create_org,
    last_email,
    new_browser,
    run_jobs,
    signup,
    token_from,
)

pytestmark = pytest.mark.db


def _add_member(owner: Browser, member: Browser, slug: str, email: str, role: str) -> None:
    response = owner.post(f"/api/v1/orgs/{slug}/invitations", json={"email": email, "role": role})
    assert response.status_code == 201, response.text
    run_jobs()
    accepted = member.post("/api/v1/invitations/accept", json={"token": token_from(last_email(email))})
    assert accepted.status_code == 200, accepted.text


def _counts(admin_engine: Engine) -> tuple[int, int, int]:
    with admin_engine.connect() as connection:
        return (
            int(connection.execute(text("SELECT count(*) FROM users")).scalar_one()),
            int(connection.execute(text("SELECT count(*) FROM organizations")).scalar_one()),
            int(connection.execute(text("SELECT count(*) FROM memberships")).scalar_one()),
        )


def test_sole_owner_of_an_organization_with_members_cannot_delete_the_account(
    app: FastAPI, admin_engine: Engine
) -> None:
    owner = signup(new_browser(app), "owner@example.com")
    slug = create_org(owner, "Shared Shop")
    member = signup(new_browser(app), "member@example.com")
    _add_member(owner, member, slug, "member@example.com", "analyst")

    response = owner.post("/api/v1/account/delete", json={"password": PASSWORD})

    assert response.status_code == 409, response.text
    assert "only owner" in response.json()["error"]["message"]
    assert _counts(admin_engine) == (2, 1, 2)
    assert member.get(f"/api/v1/orgs/{slug}").status_code == 200
    assert owner.get("/api/v1/auth/session").status_code == 200


def test_co_owner_deleting_the_account_leaves_the_organization_to_the_other_owner(
    app: FastAPI, admin_engine: Engine
) -> None:
    first = signup(new_browser(app), "first@example.com")
    slug = create_org(first, "Two Owners")
    second = signup(new_browser(app), "second@example.com")
    _add_member(first, second, slug, "second@example.com", "admin")
    second_id = second.get("/api/v1/auth/session").json()["user"]["id"]
    assert first.patch(f"/api/v1/orgs/{slug}/members/{second_id}", json={"role": "owner"}).status_code == 204

    assert first.post("/api/v1/account/delete", json={"password": PASSWORD}).status_code == 204

    assert _counts(admin_engine) == (1, 1, 1)
    assert second.get(f"/api/v1/orgs/{slug}").status_code == 200
    members = second.get(f"/api/v1/orgs/{slug}/members").json()
    assert [m["role"] for m in members] == ["owner"]


def test_deleting_the_account_removes_only_the_sole_member_organizations(
    app: FastAPI, admin_engine: Engine
) -> None:
    first = signup(new_browser(app), "solo@example.com")
    create_org(first, "Solo Shop")
    shared = create_org(first, "Shared Shop")
    second = signup(new_browser(app), "partner@example.com")
    _add_member(first, second, shared, "partner@example.com", "admin")
    second_id = second.get("/api/v1/auth/session").json()["user"]["id"]
    assert (
        first.patch(f"/api/v1/orgs/{shared}/members/{second_id}", json={"role": "owner"}).status_code == 204
    )

    assert first.post("/api/v1/account/delete", json={"password": PASSWORD}).status_code == 204

    assert _counts(admin_engine) == (1, 1, 1)
    assert second.get(f"/api/v1/orgs/{shared}").status_code == 200


def test_deleting_the_account_cancels_subscriptions_of_the_organizations_it_removes(
    app: FastAPI, admin_engine: Engine
) -> None:
    owner = signup(new_browser(app), "payer@example.com")
    slug = create_org(owner, "Paid Shop")
    with admin_engine.begin() as connection:  # type: ignore[attr-defined]
        connection.execute(
            text(
                "UPDATE organizations SET plan = 'team', billing_status = 'active', "
                "stripe_customer_id = 'cus_test', stripe_subscription_id = 'sub_test' WHERE slug = :s"
            ),
            {"s": slug},
        )
    assert owner.post("/api/v1/account/delete", json={"password": PASSWORD}).status_code == 204
    with admin_engine.connect() as connection:  # type: ignore[attr-defined]
        jobs = connection.execute(
            text("SELECT kind, payload FROM jobs WHERE kind = 'cancel_subscription'")
        ).all()
        deleted = (
            connection.execute(text("SELECT details FROM audit_events WHERE action = 'org.deleted'"))
            .scalars()
            .all()
        )
    assert [job.payload["subscription_id"] for job in jobs] == ["sub_test"]
    assert deleted[0]["slug"] == slug
