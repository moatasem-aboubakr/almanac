"""Plans and Stripe subscription billing.

The plan of an organization changes only through Stripe webhooks whose signature has been verified; what
a browser sends is never trusted for plan or price. Checkout and the customer portal are hosted by Stripe.

Webhook processing is idempotent: the event ID is inserted into ``stripe_events`` with ``ON CONFLICT DO
NOTHING`` in the same transaction as the state change, so a redelivered event changes nothing.

Stripe does not deliver events in order, so the organization's state is derived from the subscription
object each event carries rather than from the event type, under these rules:

* a canceled or expired subscription never comes back, so a stale event cannot revive one;
* a subscription other than the linked one is adopted only while the organization has no live
  subscription, and ending it never affects the linked one;
* an event from an older billing period than the one already recorded is ignored;
* an ``unpaid`` or ``paused`` subscription is shown as past due but no longer entitles the organization
  to the paid plan: its limits fall back to the free plan until a payment makes the subscription active
  again, which restores the plan from the subscription's price.

Deleting an organization cancels its live subscription through a ``cancel_subscription`` job, so Stripe
stops charging for an organization that no longer exists.

Webhook payloads must use API version 2025-03-31 or later (billing periods on subscription items and the
subscription reference under ``invoice.parent``), the version family the installed SDK targets.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

import stripe
import structlog
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session
from stripe.params.checkout import SessionCreateParams

from almanac.config import Settings
from almanac.db.models import Organization, StripeEvent
from almanac.db.session import get_context, set_context
from almanac.errors import AppError, Conflict, InvalidInput, ServiceUnavailable
from almanac.jobs import queue
from almanac.services import audit
from almanac.services.access import PLAN_LIMITS, OrgAccess, Permission, PlanLimits, usage
from almanac.services.audit import SYSTEM

log = structlog.get_logger(__name__)

PLAN_NAMES = {"free": "Free", "team": "Team", "business": "Business"}
LIVE_STATUSES = frozenset({"active", "past_due"})

_ACTIVE = frozenset({"active", "trialing"})
_PAST_DUE = frozenset({"past_due"})
_UNPAID = frozenset({"unpaid", "paused"})  # past due without the grace of keeping the paid plan
_ENDED = frozenset({"canceled", "incomplete_expired"})
_PLAN_RANK = {"free": 0, "team": 1, "business": 2}

HANDLED_EVENTS = frozenset(
    {
        "checkout.session.completed",
        "customer.subscription.created",
        "customer.subscription.updated",
        "customer.subscription.deleted",
        "invoice.payment_failed",
        "invoice.paid",
    }
)

_TIMEOUT_SECONDS = (5.0, 20.0)  # connect, read
_MAX_NETWORK_RETRIES = 2


class WebhookRejected(AppError):
    status = 400
    code = "bad_request"


@dataclass(frozen=True, slots=True)
class PlanView:
    id: str
    name: str
    monthly_price_usd: int
    limits: PlanLimits


@dataclass(frozen=True, slots=True)
class BillingView:
    plan: str
    billing_status: str
    renews_at: datetime | None
    billing_enabled: bool
    limits: PlanLimits
    usage: dict[str, int]
    plans: list[PlanView]


def overview(db: Session, access: OrgAccess, settings: Settings) -> BillingView:
    access.require(Permission.VIEW_BILLING)
    org = access.org
    return BillingView(
        plan=org.plan,
        billing_status=org.billing_status,
        renews_at=org.plan_renews_at,
        billing_enabled=settings.billing_enabled,
        limits=access.limits,
        usage=usage(db, org.id),
        plans=[
            PlanView(
                id=plan, name=PLAN_NAMES[plan], monthly_price_usd=limits.monthly_price_usd, limits=limits
            )
            for plan, limits in PLAN_LIMITS.items()
        ],
    )


# --- checkout and portal -------------------------------------------------------------------------


@lru_cache(maxsize=2)
def _client_for(api_key: str) -> stripe.StripeClient:
    return stripe.StripeClient(
        api_key,
        max_network_retries=_MAX_NETWORK_RETRIES,
        http_client=stripe.RequestsClient(timeout=_TIMEOUT_SECONDS),
    )


def _client(settings: Settings) -> stripe.StripeClient:
    if settings.stripe_secret_key is None:
        raise ServiceUnavailable(
            "Billing is not enabled on this server, so plans cannot be purchased or changed here."
        )
    return _client_for(settings.stripe_secret_key.get_secret_value())


def _price_for(settings: Settings, plan: str) -> str:
    prices = {"team": settings.stripe_price_team, "business": settings.stripe_price_business}
    if plan not in prices:
        raise InvalidInput("Choose the team or business plan.", details={"field": "plan"})
    price = prices[plan]
    if price is None:
        raise ServiceUnavailable(f"The {PLAN_NAMES[plan]} plan cannot be purchased on this server yet.")
    return price


def _plan_for(settings: Settings, price_id: str) -> str | None:
    prices = {settings.stripe_price_team: "team", settings.stripe_price_business: "business"}
    prices.pop(None, None)
    return prices.get(price_id)


def _billing_url(settings: Settings, slug: str, query: str = "") -> str:
    """The SPA's billing settings page (frontend/src/app/router.tsx: o/:slug > settings > billing)."""
    return f"{settings.public_url.rstrip('/')}/o/{slug}/settings/billing{query}"


def _log_stripe_error(action: str, exc: stripe.StripeError) -> None:
    log.error(
        "billing.stripe_error",
        action=action,
        error=type(exc).__name__,
        stripe_code=exc.code,
        http_status=exc.http_status,
        request_id=exc.request_id,
    )


def _stripe_unavailable(action: str, exc: stripe.StripeError) -> ServiceUnavailable:
    _log_stripe_error(action, exc)
    return ServiceUnavailable("Stripe could not complete the request. Try again in a minute.")


def start_checkout(db: Session, access: OrgAccess, settings: Settings, *, plan: str) -> str:
    """Create a Stripe Checkout session for a subscription to ``plan`` and return its URL."""
    access.require(Permission.MANAGE_BILLING)
    client = _client(settings)
    price = _price_for(settings, plan)
    org = access.org
    if org.billing_status in LIVE_STATUSES and org.stripe_subscription_id is not None:
        raise Conflict(
            "This organization already has a subscription. Change or cancel it in the billing portal."
        )
    metadata = {"org_id": str(org.id)}
    params: SessionCreateParams = {
        "mode": "subscription",
        "line_items": [{"price": price, "quantity": 1}],
        "client_reference_id": str(org.id),
        "metadata": metadata,
        "subscription_data": {"metadata": metadata},
        "success_url": _billing_url(settings, org.slug, "?checkout=success"),
        "cancel_url": _billing_url(settings, org.slug, "?checkout=cancelled"),
    }
    if org.stripe_customer_id is not None:
        params["customer"] = org.stripe_customer_id
    elif access.user is not None:
        params["customer_email"] = access.user.email
    try:
        session = client.v1.checkout.sessions.create(params)
    except stripe.StripeError as exc:
        raise _stripe_unavailable("checkout", exc) from exc
    if not session.url:
        raise ServiceUnavailable("Stripe did not return a checkout page. Try again in a minute.")
    audit.record(
        db,
        access.actor,
        "billing.checkout_started",
        org_id=org.id,
        target_type="organization",
        target_id=org.id,
        details={"plan": plan},
    )
    return session.url


def open_portal(db: Session, access: OrgAccess, settings: Settings) -> str:
    """Create a Stripe customer portal session for the organization's billing account; return its URL."""
    access.require(Permission.MANAGE_BILLING)
    client = _client(settings)
    org = access.org
    if org.stripe_customer_id is None:
        raise Conflict("This organization has no billing account yet. Choose a plan first.")
    try:
        session = client.v1.billing_portal.sessions.create(
            {"customer": org.stripe_customer_id, "return_url": _billing_url(settings, org.slug)}
        )
    except stripe.StripeError as exc:
        raise _stripe_unavailable("portal", exc) from exc
    audit.record(
        db, access.actor, "billing.portal_opened", org_id=org.id, target_type="organization", target_id=org.id
    )
    return session.url


# --- cancellation when an organization is deleted ------------------------------------------------


def cancel_subscription_for_deleted_org(db: Session, org: Organization) -> int | None:
    """Queue the cancellation of the organization's live Stripe subscription, inside the caller's
    transaction, so it happens exactly when the deletion commits. Call before deleting the organization.

    Returns the job ID, or None when there is nothing to cancel (or the cancellation is already queued).
    """
    subscription_id = org.stripe_subscription_id
    if subscription_id is None or org.billing_status not in LIVE_STATUSES:
        return None
    # No org_id on the job: the organization row and its jobs are deleted with it.
    return queue.enqueue(
        db,
        "cancel_subscription",
        {"subscription_id": subscription_id, "org_id": str(org.id)},
        max_attempts=8,
        dedupe_key=f"cancel-subscription:{subscription_id}",
    )


class CancellationFailed(Exception):
    """Stripe could not be reached or failed transiently; the cancellation should be tried again."""


def cancel_subscription(settings: Settings, subscription_id: str) -> bool:
    """Cancel a subscription at Stripe right away. Returns False when billing is disabled on this server.

    A subscription Stripe does not know or has already canceled counts as cancelled. Transient failures
    raise :class:`CancellationFailed`.
    """
    if settings.stripe_secret_key is None:
        log.warning("billing.cancel_skipped_billing_disabled", subscription=subscription_id)
        return False
    client = _client(settings)
    try:
        client.v1.subscriptions.cancel(subscription_id)
    except stripe.InvalidRequestError as exc:
        # 4xx: unknown or already canceled. Retrying would get the same answer.
        log.warning(
            "billing.cancel_rejected",
            subscription=subscription_id,
            stripe_code=exc.code,
            http_status=exc.http_status,
            request_id=exc.request_id,
        )
        return True
    except stripe.StripeError as exc:
        _log_stripe_error("cancel_subscription", exc)
        raise CancellationFailed(f"Stripe error: {type(exc).__name__}") from exc
    log.info("billing.subscription_cancelled", subscription=subscription_id)
    return True


# --- webhooks ------------------------------------------------------------------------------------


def _id(value: Any) -> str | None:
    """The ID of a Stripe reference, which is either an ID string or an expanded object."""
    if isinstance(value, str):
        return value or None
    if isinstance(value, dict):
        found = value.get("id")
        return found if isinstance(found, str) and found else None
    return None


def _org_id(metadata: Any) -> uuid.UUID | None:
    raw = metadata.get("org_id") if isinstance(metadata, dict) else None
    if not isinstance(raw, str):
        return None
    try:
        return uuid.UUID(raw)
    except ValueError:
        return None


def _invoice_subscription(invoice: dict[str, Any]) -> dict[str, Any]:
    parent = invoice.get("parent")
    details = parent.get("subscription_details") if isinstance(parent, dict) else None
    return details if isinstance(details, dict) else {}


def _target_org_id(event_type: str, obj: dict[str, Any]) -> uuid.UUID | None:
    if event_type.startswith("invoice."):
        return _org_id(_invoice_subscription(obj).get("metadata"))
    return _org_id(obj.get("metadata"))


def _timestamp(value: Any) -> datetime | None:
    return datetime.fromtimestamp(value, tz=UTC) if isinstance(value, int) and value > 0 else None


def _subscription_items(subscription: dict[str, Any]) -> list[dict[str, Any]]:
    items = subscription.get("items")
    data = items.get("data") if isinstance(items, dict) else None
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def _period_end(subscription: dict[str, Any]) -> datetime | None:
    ends = [_timestamp(item.get("current_period_end")) for item in _subscription_items(subscription)]
    known = [end for end in ends if end is not None]
    return max(known) if known else None


def _subscribed_plan(settings: Settings, subscription: dict[str, Any]) -> str | None:
    plans = [
        plan
        for item in _subscription_items(subscription)
        if (price := _id(item.get("price"))) is not None and (plan := _plan_for(settings, price)) is not None
    ]
    return max(plans, key=_PLAN_RANK.__getitem__) if plans else None


def handle_webhook(db: Session, settings: Settings, payload: bytes, signature: str | None) -> bool:
    """Verify and apply one Stripe webhook. Returns False when the event was already processed.

    Raises :class:`WebhookRejected` for a missing or invalid signature, a timestamp outside Stripe's
    tolerance or a malformed payload, and :class:`ServiceUnavailable` when no webhook secret is set.
    """
    if settings.stripe_webhook_secret is None:
        raise ServiceUnavailable("Stripe webhooks are not configured on this server.")
    try:
        event: stripe.Event = stripe.Webhook.construct_event(
            payload, signature, settings.stripe_webhook_secret.get_secret_value()
        )
    except stripe.SignatureVerificationError as exc:
        raise WebhookRejected("The Stripe signature is missing, invalid or too old.") from exc
    except ValueError as exc:
        raise WebhookRejected("The webhook payload is not a valid Stripe event.") from exc
    if event.type not in HANDLED_EVENTS:
        return True
    obj = event.data.object.to_dict()
    org = _locked_org(db, _target_org_id(event.type, obj))
    recorded = db.execute(
        insert(StripeEvent)
        .values(id=event.id, type=event.type, org_id=org.id if org else None)
        .on_conflict_do_nothing(index_elements=[StripeEvent.id])
        .returning(StripeEvent.id)
    ).scalar_one_or_none()
    if recorded is None:
        log.info("billing.webhook_duplicate", event_id=event.id, event_type=event.type)
        return False
    if org is None:
        log.warning("billing.webhook_unknown_org", event_id=event.id, event_type=event.type)
        return True
    customer = _id(obj.get("customer"))
    if org.stripe_customer_id is not None and customer != org.stripe_customer_id:
        log.warning(
            "billing.webhook_customer_mismatch", event_id=event.id, event_type=event.type, org_id=str(org.id)
        )
        return True
    if event.type == "checkout.session.completed":
        _on_checkout_completed(org, obj, customer)
    elif event.type.startswith("customer.subscription."):
        _on_subscription(db, settings, org, obj, customer=customer, event=event)
    else:
        _on_invoice(db, org, obj, event)
    return True


def _locked_org(db: Session, org_id: uuid.UUID | None) -> Organization | None:
    if org_id is None:
        return None
    set_context(db, get_context(db).with_org(org_id))
    return db.get(Organization, org_id, with_for_update=True)


def _on_checkout_completed(org: Organization, session: dict[str, Any], customer: str | None) -> None:
    """Link the Stripe customer, so the portal works and later checkouts reuse it. The plan itself is set
    by the subscription events, which carry the price and status."""
    if session.get("mode") == "subscription" and customer is not None and org.stripe_customer_id is None:
        org.stripe_customer_id = customer


def _on_subscription(
    db: Session,
    settings: Settings,
    org: Organization,
    subscription: dict[str, Any],
    *,
    customer: str | None,
    event: stripe.Event,
) -> None:
    subscription_id = _id(subscription.get("id"))
    status = subscription.get("status")
    if subscription_id is None or not isinstance(status, str):
        log.warning("billing.webhook_malformed_subscription", event_id=event.id)
        return
    period_end = _period_end(subscription)
    reason = _stale_reason(org, subscription_id, status, period_end)
    if reason is not None:
        log.info("billing.webhook_stale", event_id=event.id, org_id=str(org.id), reason=reason)
        return
    if status in _ACTIVE:
        plan = _subscribed_plan(settings, subscription)
        if plan is None:
            log.warning(
                "billing.webhook_unknown_price",
                event_id=event.id,
                org_id=str(org.id),
                subscription=subscription_id,
            )
            return
        _set_state(db, org, event, plan=plan, status="active", renews_at=period_end)
    elif status in _PAST_DUE:
        _set_state(db, org, event, plan=org.plan, status="past_due", renews_at=period_end)
    elif status in _UNPAID:
        _set_state(db, org, event, plan="free", status="past_due", renews_at=period_end)
    elif status in _ENDED:
        _set_state(db, org, event, plan="free", status="canceled", renews_at=None)
    else:  # incomplete: the first payment has not succeeded yet, so nothing is granted
        return
    org.stripe_subscription_id = subscription_id
    if org.stripe_customer_id is None:
        org.stripe_customer_id = customer


def _stale_reason(
    org: Organization, subscription_id: str, status: str, period_end: datetime | None
) -> str | None:
    """Why an event about this subscription must not change the organization, or None if it may."""
    linked = org.stripe_subscription_id
    if linked is not None and linked != subscription_id:
        if status in _ENDED:
            return "another subscription is linked; this one ending changes nothing"
        if org.billing_status in LIVE_STATUSES:
            return "another live subscription is linked"
        return None
    if linked == subscription_id and org.billing_status == "canceled":
        return "the subscription has already ended"
    if (
        status not in _ENDED
        and period_end is not None
        and org.plan_renews_at is not None
        and period_end < org.plan_renews_at
    ):
        return "the event describes an earlier billing period"
    return None


def _on_invoice(db: Session, org: Organization, invoice: dict[str, Any], event: stripe.Event) -> None:
    """Payment results flag the linked subscription promptly; the subscription events that follow carry
    the authoritative status."""
    subscription_id = _id(_invoice_subscription(invoice).get("subscription"))
    if subscription_id is None or subscription_id != org.stripe_subscription_id:
        return
    if event.type == "invoice.payment_failed" and org.billing_status == "active":
        _set_state(db, org, event, plan=org.plan, status="past_due", renews_at=org.plan_renews_at)
    elif event.type == "invoice.paid" and org.billing_status == "past_due":
        _set_state(db, org, event, plan=org.plan, status="active", renews_at=org.plan_renews_at)


def _set_state(
    db: Session, org: Organization, event: stripe.Event, *, plan: str, status: str, renews_at: datetime | None
) -> None:
    previous_plan, previous_status = org.plan, org.billing_status
    org.plan, org.billing_status, org.plan_renews_at = plan, status, renews_at
    if (plan, status) == (previous_plan, previous_status):
        return
    audit.record(
        db,
        SYSTEM,
        "billing.plan_changed",
        org_id=org.id,
        target_type="organization",
        target_id=org.id,
        details={
            "from_plan": previous_plan,
            "to_plan": plan,
            "from_status": previous_status,
            "to_status": status,
            "stripe_event_id": event.id,
            "stripe_event_type": event.type,
        },
    )
