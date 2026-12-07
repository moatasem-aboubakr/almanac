"""Plans, Stripe Checkout and customer portal sessions, and the Stripe webhook."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel

from almanac.api.deps import DbDep, OrgDep, SettingsDep
from almanac.api.routes.orgs import LimitsOut
from almanac.services import billing
from almanac.services.access import PlanLimits

router = APIRouter(prefix="/api/v1", tags=["billing"])

MAX_WEBHOOK_BYTES = 1024 * 1024


class PlanOut(BaseModel):
    id: str
    name: str
    monthly_price_usd: int
    limits: LimitsOut


class BillingOut(BaseModel):
    plan: str
    billing_status: str
    renews_at: datetime | None
    billing_enabled: bool
    limits: LimitsOut
    usage: dict[str, int]
    plans: list[PlanOut]


class CheckoutIn(BaseModel):
    plan: Literal["team", "business"]


class RedirectOut(BaseModel):
    url: str


class WebhookOut(BaseModel):
    received: bool
    duplicate: bool


def _limits_out(limits: PlanLimits) -> LimitsOut:
    return LimitsOut(
        max_skus=limits.max_skus,
        runs_per_month=limits.runs_per_month,
        max_members=limits.max_members,
        max_api_keys=limits.max_api_keys,
    )


async def _raw_body(request: Request) -> bytes:
    """The exact bytes Stripe signed, read with a size cap."""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_WEBHOOK_BYTES:
            raise billing.WebhookRejected("The webhook payload is too large.")
    return bytes(body)


@router.get("/orgs/{slug}/billing")
def get_billing(db: DbDep, access: OrgDep, settings: SettingsDep) -> BillingOut:
    view = billing.overview(db, access, settings)
    return BillingOut(
        plan=view.plan,
        billing_status=view.billing_status,
        renews_at=view.renews_at,
        billing_enabled=view.billing_enabled,
        limits=_limits_out(view.limits),
        usage=view.usage,
        plans=[
            PlanOut(id=p.id, name=p.name, monthly_price_usd=p.monthly_price_usd, limits=_limits_out(p.limits))
            for p in view.plans
        ],
    )


@router.post("/orgs/{slug}/billing/checkout")
def start_checkout(body: CheckoutIn, db: DbDep, access: OrgDep, settings: SettingsDep) -> RedirectOut:
    url = billing.start_checkout(db, access, settings, plan=body.plan)
    db.commit()
    return RedirectOut(url=url)


@router.post("/orgs/{slug}/billing/portal")
def open_portal(db: DbDep, access: OrgDep, settings: SettingsDep) -> RedirectOut:
    url = billing.open_portal(db, access, settings)
    db.commit()
    return RedirectOut(url=url)


@router.post("/billing/webhook")
def stripe_webhook(
    payload: Annotated[bytes, Depends(_raw_body)],
    db: DbDep,
    settings: SettingsDep,
    stripe_signature: Annotated[str | None, Header()] = None,
) -> WebhookOut:
    processed = billing.handle_webhook(db, settings, payload, stripe_signature)
    db.commit()
    return WebhookOut(received=True, duplicate=not processed)
