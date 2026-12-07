"""Billing: Checkout and portal sessions (outbound Stripe calls replaced) and signed webhooks (verified for
real, with signatures computed here exactly as Stripe computes them)."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest
import stripe
from fastapi import FastAPI
from sqlalchemy import Engine, text

from almanac.config import get_settings
from tests.api.helpers import Browser, create_org, last_email, new_browser, run_jobs, signup, token_from

pytestmark = pytest.mark.db

WEBHOOK_SECRET = "whsec_test_0123456789abcdef"
PRICE_TEAM = "price_team_test"
PRICE_BUSINESS = "price_business_test"
WEBHOOK = "/api/v1/billing/webhook"


@dataclass
class FakeStripe:
    """Records the parameters of outbound Checkout and portal calls and answers like Stripe would."""

    checkout_calls: list[dict[str, Any]] = field(default_factory=list)
    portal_calls: list[dict[str, Any]] = field(default_factory=list)
    error: stripe.StripeError | None = None


@pytest.fixture
def stripe_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("ALMANAC_STRIPE_SECRET_KEY", "sk_test_not_a_real_key")
    monkeypatch.setenv("ALMANAC_STRIPE_WEBHOOK_SECRET", WEBHOOK_SECRET)
    monkeypatch.setenv("ALMANAC_STRIPE_PRICE_TEAM", PRICE_TEAM)
    monkeypatch.setenv("ALMANAC_STRIPE_PRICE_BUSINESS", PRICE_BUSINESS)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def fake_stripe(monkeypatch: pytest.MonkeyPatch) -> FakeStripe:
    fake = FakeStripe()

    def checkout_create(service: object, params: dict[str, Any], options: object = None) -> SimpleNamespace:
        if fake.error is not None:
            raise fake.error
        fake.checkout_calls.append(params)
        return SimpleNamespace(url="https://checkout.stripe.com/c/pay/cs_test_1")

    def portal_create(service: object, params: dict[str, Any], options: object = None) -> SimpleNamespace:
        if fake.error is not None:
            raise fake.error
        fake.portal_calls.append(params)
        return SimpleNamespace(url="https://billing.stripe.com/p/session/test_1")

    monkeypatch.setattr(stripe.checkout.SessionService, "create", checkout_create)
    monkeypatch.setattr(stripe.billing_portal.SessionService, "create", portal_create)
    return fake


def _signature(body: bytes, *, secret: str = WEBHOOK_SECRET, timestamp: int | None = None) -> str:
    t = int(time.time()) if timestamp is None else timestamp
    digest = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={t},v1={digest}"


def _event(event_type: str, obj: dict[str, Any], event_id: str | None = None) -> dict[str, Any]:
    return {
        "id": event_id or f"evt_{uuid.uuid4().hex}",
        "object": "event",
        "type": event_type,
        "created": int(time.time()),
        "livemode": False,
        "data": {"object": obj},
    }


def _subscription(
    org_id: str,
    *,
    status: str = "active",
    price: str = PRICE_TEAM,
    sub_id: str = "sub_1",
    customer: str = "cus_1",
    period_end: int = 1_800_000_000,
) -> dict[str, Any]:
    return {
        "id": sub_id,
        "object": "subscription",
        "customer": customer,
        "status": status,
        "metadata": {"org_id": org_id},
        "items": {
            "object": "list",
            "data": [
                {
                    "id": "si_1",
                    "object": "subscription_item",
                    "price": {"id": price, "object": "price"},
                    "current_period_end": period_end,
                }
            ],
        },
    }


def _invoice(org_id: str, *, sub_id: str = "sub_1", customer: str = "cus_1") -> dict[str, Any]:
    return {
        "id": f"in_{uuid.uuid4().hex[:12]}",
        "object": "invoice",
        "customer": customer,
        "parent": {
            "type": "subscription_details",
            "subscription_details": {"subscription": sub_id, "metadata": {"org_id": org_id}},
        },
    }


def _checkout_completed(org_id: str, *, customer: str = "cus_1") -> dict[str, Any]:
    return {
        "id": "cs_test_1",
        "object": "checkout.session",
        "mode": "subscription",
        "customer": customer,
        "subscription": "sub_1",
        "client_reference_id": org_id,
        "metadata": {"org_id": org_id},
    }


def _send(app: FastAPI, event: dict[str, Any], **signature: Any) -> Any:
    body = json.dumps(event).encode()
    headers = {"Stripe-Signature": _signature(body, **signature), "Content-Type": "application/json"}
    return new_browser(app).client.post(WEBHOOK, content=body, headers=headers)


def _deliver(app: FastAPI, event: dict[str, Any]) -> dict[str, Any]:
    response = _send(app, event)
    assert response.status_code == 200, response.text
    return dict(response.json())


def _owner_org(app: FastAPI) -> tuple[Browser, str, str]:
    owner = signup(new_browser(app), "owner@example.com")
    slug = create_org(owner, "Corner Shop")
    return owner, slug, str(owner.get(f"/api/v1/orgs/{slug}").json()["id"])


def _state(owner: Browser, slug: str) -> tuple[str, str, int]:
    org = owner.get(f"/api/v1/orgs/{slug}").json()
    return org["plan"], org["billing_status"], org["limits"]["max_skus"]


def _plan_changes(admin_engine: Engine) -> list[dict[str, Any]]:
    with admin_engine.connect() as connection:
        return [
            dict(row)
            for row in connection.execute(
                text(
                    "SELECT details FROM audit_events "
                    "WHERE action = 'billing.plan_changed' ORDER BY created_at"
                )
            ).scalars()
        ]


def _join_as(app: FastAPI, owner: Browser, slug: str, email: str, role: str) -> Browser:
    response = owner.post(f"/api/v1/orgs/{slug}/invitations", json={"email": email, "role": role})
    assert response.status_code == 201, response.text
    run_jobs()
    token = token_from(last_email(email))
    member = signup(new_browser(app), email)
    assert member.post("/api/v1/invitations/accept", json={"token": token}).status_code == 200
    return member


# --- overview, checkout and portal ---------------------------------------------------------------


def test_overview_lists_plans_and_is_hidden_from_analysts(app: FastAPI, stripe_env: None) -> None:
    owner, slug, _ = _owner_org(app)
    view = owner.get(f"/api/v1/orgs/{slug}/billing").json()
    assert view["plan"] == "free"
    assert view["billing_status"] == "none"
    assert view["billing_enabled"] is True
    assert view["limits"]["max_skus"] == 200
    assert view["usage"]["members"] == 1
    assert [(p["id"], p["monthly_price_usd"]) for p in view["plans"]] == [
        ("free", 0),
        ("team", 49),
        ("business", 199),
    ]
    analyst = _join_as(app, owner, slug, "analyst@example.com", "analyst")
    assert analyst.get(f"/api/v1/orgs/{slug}/billing").status_code == 403


def test_owner_checkout_uses_configured_price_and_tags_the_organization(
    app: FastAPI, stripe_env: None, fake_stripe: FakeStripe, admin_engine: Engine
) -> None:
    owner, slug, org_id = _owner_org(app)
    response = owner.post(f"/api/v1/orgs/{slug}/billing/checkout", json={"plan": "team"})
    assert response.status_code == 200, response.text
    assert response.json() == {"url": "https://checkout.stripe.com/c/pay/cs_test_1"}
    (params,) = fake_stripe.checkout_calls
    assert params["mode"] == "subscription"
    assert params["line_items"] == [{"price": PRICE_TEAM, "quantity": 1}]
    assert params["client_reference_id"] == org_id
    assert params["metadata"] == {"org_id": org_id}
    assert params["subscription_data"] == {"metadata": {"org_id": org_id}}
    assert params["customer_email"] == "owner@example.com"
    assert "customer" not in params
    assert params["success_url"] == f"http://localhost:8000/o/{slug}/settings/billing?checkout=success"
    assert params["cancel_url"] == f"http://localhost:8000/o/{slug}/settings/billing?checkout=cancelled"
    # Starting a checkout grants nothing; only a verified webhook does.
    assert _state(owner, slug) == ("free", "none", 200)
    with admin_engine.connect() as connection:
        actions = connection.execute(text("SELECT action FROM audit_events")).scalars().all()
    assert "billing.checkout_started" in actions

    assert owner.post(f"/api/v1/orgs/{slug}/billing/checkout", json={"plan": "enterprise"}).status_code == 422
    assert owner.post(f"/api/v1/orgs/{slug}/billing/checkout", json={"plan": "free"}).status_code == 422


def test_checkout_reuses_the_customer_and_refuses_a_second_live_subscription(
    app: FastAPI, stripe_env: None, fake_stripe: FakeStripe
) -> None:
    owner, slug, org_id = _owner_org(app)
    _deliver(app, _event("checkout.session.completed", _checkout_completed(org_id)))
    _deliver(app, _event("customer.subscription.created", _subscription(org_id)))
    conflict = owner.post(f"/api/v1/orgs/{slug}/billing/checkout", json={"plan": "business"})
    assert conflict.status_code == 409

    _deliver(app, _event("customer.subscription.deleted", _subscription(org_id, status="canceled")))
    assert owner.post(f"/api/v1/orgs/{slug}/billing/checkout", json={"plan": "business"}).status_code == 200
    params = fake_stripe.checkout_calls[-1]
    assert params["customer"] == "cus_1"
    assert "customer_email" not in params
    assert params["line_items"] == [{"price": PRICE_BUSINESS, "quantity": 1}]


def test_only_the_owner_can_start_checkout_or_open_the_portal(
    app: FastAPI, stripe_env: None, fake_stripe: FakeStripe
) -> None:
    owner, slug, _ = _owner_org(app)
    admin = _join_as(app, owner, slug, "admin@example.com", "admin")
    assert admin.get(f"/api/v1/orgs/{slug}/billing").status_code == 200
    denied = admin.post(f"/api/v1/orgs/{slug}/billing/checkout", json={"plan": "team"})
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "forbidden"
    assert admin.post(f"/api/v1/orgs/{slug}/billing/portal").status_code == 403

    key = owner.post(f"/api/v1/orgs/{slug}/api-keys", json={"name": "ci", "scope": "write"}).json()["secret"]
    machine = new_browser(app).client
    headers = {"Authorization": f"Bearer {key}"}
    assert (
        machine.post(
            f"/api/v1/orgs/{slug}/billing/checkout", json={"plan": "team"}, headers=headers
        ).status_code
        == 403
    )

    outsider = signup(new_browser(app), "outsider@example.com")
    assert outsider.post(f"/api/v1/orgs/{slug}/billing/checkout", json={"plan": "team"}).status_code == 404
    assert fake_stripe.checkout_calls == []
    assert fake_stripe.portal_calls == []


def test_portal_needs_a_billing_account(app: FastAPI, stripe_env: None, fake_stripe: FakeStripe) -> None:
    owner, slug, org_id = _owner_org(app)
    assert owner.post(f"/api/v1/orgs/{slug}/billing/portal").status_code == 409
    _deliver(app, _event("checkout.session.completed", _checkout_completed(org_id)))
    response = owner.post(f"/api/v1/orgs/{slug}/billing/portal")
    assert response.status_code == 200, response.text
    assert response.json() == {"url": "https://billing.stripe.com/p/session/test_1"}
    assert fake_stripe.portal_calls == [
        {"customer": "cus_1", "return_url": f"http://localhost:8000/o/{slug}/settings/billing"}
    ]


def test_stripe_failure_is_reported_as_unavailable(
    app: FastAPI, stripe_env: None, fake_stripe: FakeStripe
) -> None:
    owner, slug, _ = _owner_org(app)
    fake_stripe.error = stripe.APIConnectionError("network unreachable")
    response = owner.post(f"/api/v1/orgs/{slug}/billing/checkout", json={"plan": "team"})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "unavailable"


def test_billing_disabled_answers_503_honestly(app: FastAPI) -> None:
    owner, slug, _ = _owner_org(app)
    assert owner.get(f"/api/v1/orgs/{slug}/billing").json()["billing_enabled"] is False
    for path, body in (("checkout", {"plan": "team"}), ("portal", None)):
        response = owner.post(f"/api/v1/orgs/{slug}/billing/{path}", json=body)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "unavailable"
        assert "not enabled" in response.json()["error"]["message"]
    event = _event("customer.subscription.created", _subscription(str(uuid.uuid4())))
    assert _send(app, event).status_code == 503
    assert _state(owner, slug) == ("free", "none", 200)


# --- webhook verification ------------------------------------------------------------------------


def test_webhook_rejects_bad_signatures_and_payloads(app: FastAPI, stripe_env: None) -> None:
    owner, slug, org_id = _owner_org(app)
    event = _event("customer.subscription.created", _subscription(org_id))
    body = json.dumps(event).encode()
    client = new_browser(app).client

    assert _send(app, event, secret="whsec_wrong").status_code == 400
    assert client.post(WEBHOOK, content=body).status_code == 400
    assert client.post(WEBHOOK, content=body, headers={"Stripe-Signature": "garbage"}).status_code == 400
    tampered = body.replace(PRICE_TEAM.encode(), PRICE_BUSINESS.encode())
    assert (
        client.post(WEBHOOK, content=tampered, headers={"Stripe-Signature": _signature(body)}).status_code
        == 400
    )
    not_json = b"not json"
    assert (
        client.post(WEBHOOK, content=not_json, headers={"Stripe-Signature": _signature(not_json)}).status_code
        == 400
    )
    assert _state(owner, slug) == ("free", "none", 200)


def test_webhook_rejects_a_replayed_timestamp_outside_tolerance(app: FastAPI, stripe_env: None) -> None:
    owner, slug, org_id = _owner_org(app)
    event = _event("customer.subscription.created", _subscription(org_id))
    response = _send(app, event, timestamp=int(time.time()) - 301)
    assert response.status_code == 400
    assert _state(owner, slug) == ("free", "none", 200)
    assert _send(app, event, timestamp=int(time.time()) - 60).status_code == 200
    assert _state(owner, slug) == ("team", "active", 2_000)


def test_duplicate_event_is_acknowledged_without_change(
    app: FastAPI, stripe_env: None, admin_engine: Engine
) -> None:
    owner, slug, org_id = _owner_org(app)
    upgrade = _event("customer.subscription.created", _subscription(org_id))
    assert _deliver(app, upgrade) == {"received": True, "duplicate": False}
    _deliver(app, _event("customer.subscription.deleted", _subscription(org_id, status="canceled")))
    assert _state(owner, slug) == ("free", "canceled", 200)

    assert _deliver(app, upgrade) == {"received": True, "duplicate": True}
    assert _state(owner, slug) == ("free", "canceled", 200)
    assert len(_plan_changes(admin_engine)) == 2
    with admin_engine.connect() as connection:
        stored = connection.execute(
            text("SELECT id, org_id FROM stripe_events WHERE id = :id"), {"id": upgrade["id"]}
        ).one()
    assert str(stored.org_id) == org_id


# --- state changes -------------------------------------------------------------------------------


def test_upgrade_then_cancellation_lowers_limits(
    app: FastAPI, stripe_env: None, admin_engine: Engine
) -> None:
    owner, slug, org_id = _owner_org(app)
    _deliver(app, _event("checkout.session.completed", _checkout_completed(org_id)))
    assert _state(owner, slug) == ("free", "none", 200)

    _deliver(app, _event("customer.subscription.created", _subscription(org_id)))
    assert _state(owner, slug) == ("team", "active", 2_000)
    billing = owner.get(f"/api/v1/orgs/{slug}/billing").json()
    assert billing["renews_at"].startswith("2027-01-15")

    _deliver(app, _event("customer.subscription.updated", _subscription(org_id, price=PRICE_BUSINESS)))
    assert _state(owner, slug) == ("business", "active", 25_000)
    for name in ("first", "second"):
        assert (
            owner.post(f"/api/v1/orgs/{slug}/api-keys", json={"name": name, "scope": "read"}).status_code
            == 201
        )

    _deliver(app, _event("customer.subscription.deleted", _subscription(org_id, status="canceled")))
    assert _state(owner, slug) == ("free", "canceled", 200)
    assert owner.get(f"/api/v1/orgs/{slug}/billing").json()["renews_at"] is None
    refused = owner.post(f"/api/v1/orgs/{slug}/api-keys", json={"name": "third", "scope": "read"})
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "plan_limit"

    # A late update about the ended subscription cannot bring it back.
    _deliver(app, _event("customer.subscription.updated", _subscription(org_id, price=PRICE_BUSINESS)))
    assert _state(owner, slug) == ("free", "canceled", 200)
    changes = _plan_changes(admin_engine)
    assert [(c["from_plan"], c["to_plan"]) for c in changes] == [
        ("free", "team"),
        ("team", "business"),
        ("business", "free"),
    ]
    assert changes[0]["stripe_event_type"] == "customer.subscription.created"


def test_payment_failure_marks_past_due_and_keeps_the_plan(app: FastAPI, stripe_env: None) -> None:
    owner, slug, org_id = _owner_org(app)
    _deliver(app, _event("customer.subscription.created", _subscription(org_id)))
    _deliver(app, _event("invoice.payment_failed", _invoice(org_id)))
    assert _state(owner, slug) == ("team", "past_due", 2_000)
    _deliver(app, _event("invoice.paid", _invoice(org_id)))
    assert _state(owner, slug) == ("team", "active", 2_000)
    # An invoice of a subscription that is not the organization's changes nothing.
    _deliver(app, _event("invoice.payment_failed", _invoice(org_id)))
    _deliver(app, _event("invoice.paid", _invoice(org_id, sub_id="sub_other")))
    assert _state(owner, slug) == ("team", "past_due", 2_000)


@pytest.mark.parametrize("status", ["unpaid", "paused"])
def test_unpaid_or_paused_subscription_falls_back_to_free_limits(
    app: FastAPI, stripe_env: None, fake_stripe: FakeStripe, status: str
) -> None:
    owner, slug, org_id = _owner_org(app)
    _deliver(app, _event("checkout.session.completed", _checkout_completed(org_id)))
    _deliver(app, _event("customer.subscription.created", _subscription(org_id, price=PRICE_BUSINESS)))
    assert _state(owner, slug) == ("business", "active", 25_000)
    _deliver(
        app,
        _event("customer.subscription.updated", _subscription(org_id, price=PRICE_BUSINESS, status=status)),
    )
    # Still shown as overdue and still linked (no second checkout), but without the paid limits.
    assert _state(owner, slug) == ("free", "past_due", 200)
    assert owner.get(f"/api/v1/orgs/{slug}/billing").json()["billing_status"] == "past_due"
    assert owner.post(f"/api/v1/orgs/{slug}/billing/checkout", json={"plan": "team"}).status_code == 409
    assert owner.post(f"/api/v1/orgs/{slug}/billing/portal").status_code == 200
    # Paying again makes the subscription active, which restores the plan from its price.
    _deliver(app, _event("customer.subscription.updated", _subscription(org_id, price=PRICE_BUSINESS)))
    assert _state(owner, slug) == ("business", "active", 25_000)


def test_unknown_price_is_ignored_safely(app: FastAPI, stripe_env: None, admin_engine: Engine) -> None:
    owner, slug, org_id = _owner_org(app)
    event = _event("customer.subscription.created", _subscription(org_id, price="price_from_elsewhere"))
    assert _deliver(app, event) == {"received": True, "duplicate": False}
    assert _state(owner, slug) == ("free", "none", 200)
    assert _plan_changes(admin_engine) == []
    _deliver(app, _event("customer.subscription.updated", _subscription(org_id)))
    assert _state(owner, slug) == ("team", "active", 2_000)


def test_events_naming_another_customer_or_no_organization_change_nothing(
    app: FastAPI, stripe_env: None
) -> None:
    owner, slug, org_id = _owner_org(app)
    _deliver(app, _event("checkout.session.completed", _checkout_completed(org_id)))
    foreign = _subscription(org_id, price=PRICE_BUSINESS, customer="cus_someone_else", sub_id="sub_x")
    _deliver(app, _event("customer.subscription.created", foreign))
    assert _state(owner, slug) == ("free", "none", 200)

    orphan = _subscription(org_id, price=PRICE_BUSINESS)
    orphan["metadata"] = {}
    _deliver(app, _event("customer.subscription.created", orphan))
    malformed = _subscription(org_id, price=PRICE_BUSINESS)
    malformed["metadata"] = {"org_id": "'; DROP TABLE organizations; --"}
    _deliver(app, _event("customer.subscription.created", malformed))
    _deliver(
        app, _event("customer.subscription.created", _subscription(str(uuid.uuid4()), price=PRICE_BUSINESS))
    )
    assert _state(owner, slug) == ("free", "none", 200)


def test_out_of_order_events_follow_the_subscription_state(app: FastAPI, stripe_env: None) -> None:
    owner, slug, org_id = _owner_org(app)
    # The update for the current billing period arrives before the older one.
    _deliver(app, _event("customer.subscription.updated", _subscription(org_id, period_end=1_800_000_000)))
    stale = _subscription(org_id, status="past_due", period_end=1_797_000_000)
    _deliver(app, _event("customer.subscription.updated", stale))
    assert _state(owner, slug) == ("team", "active", 2_000)

    # After the subscription ends, the customer subscribes again; the old subscription's late events and
    # its deletion do not touch the new one.
    _deliver(app, _event("customer.subscription.deleted", _subscription(org_id, status="canceled")))
    _deliver(
        app,
        _event("customer.subscription.created", _subscription(org_id, sub_id="sub_2", price=PRICE_BUSINESS)),
    )
    assert _state(owner, slug) == ("business", "active", 25_000)
    _deliver(app, _event("customer.subscription.updated", _subscription(org_id, status="past_due")))
    _deliver(app, _event("customer.subscription.deleted", _subscription(org_id, status="canceled")))
    assert _state(owner, slug) == ("business", "active", 25_000)

    # A subscription whose first payment is still pending grants nothing.
    _deliver(
        app, _event("customer.subscription.deleted", _subscription(org_id, sub_id="sub_2", status="canceled"))
    )
    _deliver(
        app,
        _event("customer.subscription.created", _subscription(org_id, sub_id="sub_3", status="incomplete")),
    )
    assert _state(owner, slug) == ("free", "canceled", 200)


# --- organization deletion -----------------------------------------------------------------------


@pytest.fixture
def stripe_cancels(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replaces only the outbound subscription-cancel call; records the subscription IDs."""
    cancelled: list[str] = []

    def cancel(
        service: object, subscription_id: str, params: object = None, options: object = None
    ) -> object:
        cancelled.append(subscription_id)
        return SimpleNamespace(id=subscription_id, status="canceled")

    monkeypatch.setattr(stripe.SubscriptionService, "cancel", cancel)
    return cancelled


def _jobs(admin_engine: Engine, kind: str) -> list[tuple[str, int, dict[str, Any]]]:
    with admin_engine.connect() as connection:
        return [
            (row.status, row.attempts, dict(row.payload))
            for row in connection.execute(
                text("SELECT status, attempts, payload FROM jobs WHERE kind = :k ORDER BY id"), {"k": kind}
            )
        ]


def test_deleting_an_organization_cancels_its_subscription(
    app: FastAPI, stripe_env: None, stripe_cancels: list[str], admin_engine: Engine
) -> None:
    owner, slug, org_id = _owner_org(app)
    _deliver(app, _event("checkout.session.completed", _checkout_completed(org_id)))
    _deliver(app, _event("customer.subscription.created", _subscription(org_id)))
    assert _state(owner, slug)[:2] == ("team", "active")
    assert owner.post(f"/api/v1/orgs/{slug}/delete", json={"confirm_slug": slug}).status_code == 204
    run_jobs()
    assert stripe_cancels == ["sub_1"]
    assert [
        (status, payload["subscription_id"])
        for status, _, payload in _jobs(admin_engine, "cancel_subscription")
    ] == [("succeeded", "sub_1")]
    # Stripe's follow-up event finds no organization and is acknowledged.
    _deliver(app, _event("customer.subscription.deleted", _subscription(org_id, status="canceled")))


def test_deleting_an_organization_without_a_live_subscription_cancels_nothing(
    app: FastAPI, stripe_env: None, stripe_cancels: list[str], admin_engine: Engine
) -> None:
    owner, slug, org_id = _owner_org(app)
    _deliver(app, _event("customer.subscription.created", _subscription(org_id)))
    _deliver(app, _event("customer.subscription.deleted", _subscription(org_id, status="canceled")))
    assert owner.post(f"/api/v1/orgs/{slug}/delete", json={"confirm_slug": slug}).status_code == 204
    run_jobs()
    assert stripe_cancels == []
    assert _jobs(admin_engine, "cancel_subscription") == []


def test_subscription_cancellation_retries_transient_stripe_errors(
    app: FastAPI, stripe_env: None, monkeypatch: pytest.MonkeyPatch, admin_engine: Engine
) -> None:
    errors: list[stripe.StripeError] = [
        stripe.APIConnectionError("network down"),
        stripe.InvalidRequestError("No such subscription: 'sub_1'", param="id", code="resource_missing"),
    ]

    def cancel(
        service: object, subscription_id: str, params: object = None, options: object = None
    ) -> object:
        raise errors.pop(0)

    monkeypatch.setattr(stripe.SubscriptionService, "cancel", cancel)
    owner, slug, org_id = _owner_org(app)
    _deliver(app, _event("customer.subscription.created", _subscription(org_id)))
    assert owner.post(f"/api/v1/orgs/{slug}/delete", json={"confirm_slug": slug}).status_code == 204
    run_jobs()
    assert [status for status, _, _ in _jobs(admin_engine, "cancel_subscription")] == ["queued"]
    with admin_engine.begin() as connection:
        connection.execute(text("UPDATE jobs SET run_after = now() WHERE kind = 'cancel_subscription'"))
    run_jobs()
    # Stripe no longer knowing the subscription counts as done: no endless retries.
    assert [(status, attempts) for status, attempts, _ in _jobs(admin_engine, "cancel_subscription")] == [
        ("succeeded", 2)
    ]
    assert errors == []


def test_subscription_cancellation_does_nothing_when_billing_is_disabled(
    app: FastAPI, stripe_cancels: list[str], admin_engine: Engine
) -> None:
    owner, slug, _ = _owner_org(app)
    with admin_engine.begin() as connection:  # a subscription linked while billing was still enabled
        connection.execute(
            text(
                "UPDATE organizations SET plan = 'team', billing_status = 'active',"
                " stripe_customer_id = 'cus_1', stripe_subscription_id = 'sub_1' WHERE slug = :s"
            ),
            {"s": slug},
        )
    assert owner.post(f"/api/v1/orgs/{slug}/delete", json={"confirm_slug": slug}).status_code == 204
    run_jobs()
    assert stripe_cancels == []
    assert [status for status, _, _ in _jobs(admin_engine, "cancel_subscription")] == ["succeeded"]
