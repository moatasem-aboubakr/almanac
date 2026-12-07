"""Who may do what inside an organization, and the plan limits that apply to it."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from almanac.db.models import ApiKey, ForecastRun, Invitation, Membership, Organization, Sku, User
from almanac.db.session import get_context, set_context
from almanac.errors import NotFound, PermissionDenied, PlanLimitExceeded
from almanac.services.audit import Actor


class Permission(StrEnum):
    READ = "read"
    WRITE_DATA = "write_data"
    MANAGE_MEMBERS = "manage_members"
    MANAGE_API_KEYS = "manage_api_keys"
    MANAGE_SETTINGS = "manage_settings"
    VIEW_AUDIT = "view_audit"
    VIEW_BILLING = "view_billing"
    MANAGE_BILLING = "manage_billing"
    DELETE_ORG = "delete_org"


_VIEWER = frozenset({Permission.READ})
_ANALYST = _VIEWER | {Permission.WRITE_DATA}
_ADMIN = _ANALYST | {
    Permission.MANAGE_MEMBERS,
    Permission.MANAGE_API_KEYS,
    Permission.MANAGE_SETTINGS,
    Permission.VIEW_AUDIT,
    Permission.VIEW_BILLING,
}
_OWNER = _ADMIN | {Permission.MANAGE_BILLING, Permission.DELETE_ORG}

ROLE_PERMISSIONS: dict[str, frozenset[Permission]] = {
    "viewer": _VIEWER,
    "analyst": _ANALYST,
    "admin": _ADMIN,
    "owner": _OWNER,
}
SCOPE_PERMISSIONS: dict[str, frozenset[Permission]] = {"read": _VIEWER, "write": _ANALYST}
ROLE_RANK = {"viewer": 0, "analyst": 1, "admin": 2, "owner": 3}


@dataclass(frozen=True, slots=True)
class PlanLimits:
    max_skus: int
    runs_per_month: int
    max_members: int
    max_api_keys: int
    monthly_price_usd: int


PLAN_LIMITS: dict[str, PlanLimits] = {
    "free": PlanLimits(max_skus=200, runs_per_month=10, max_members=2, max_api_keys=1, monthly_price_usd=0),
    "team": PlanLimits(
        max_skus=2_000, runs_per_month=100, max_members=10, max_api_keys=5, monthly_price_usd=49
    ),
    "business": PlanLimits(
        max_skus=25_000, runs_per_month=500, max_members=50, max_api_keys=20, monthly_price_usd=199
    ),
}


@dataclass(frozen=True, slots=True)
class OrgAccess:
    """The caller's standing in one organization. Exactly one of ``user`` and ``api_key`` is set."""

    org: Organization
    role: str | None
    user: User | None
    api_key: ApiKey | None
    ip_address: str | None

    @property
    def permissions(self) -> frozenset[Permission]:
        if self.api_key is not None:
            return SCOPE_PERMISSIONS[self.api_key.scope]
        return ROLE_PERMISSIONS[self.role] if self.role else frozenset()

    @property
    def actor(self) -> Actor:
        return Actor(
            user_id=self.user.id if self.user else None,
            api_key_id=self.api_key.id if self.api_key else None,
            ip_address=self.ip_address,
        )

    def require(self, permission: Permission) -> None:
        if permission not in self.permissions:
            raise PermissionDenied("You do not have permission to do this in this organization.")

    @property
    def limits(self) -> PlanLimits:
        return PLAN_LIMITS[self.org.plan]


def resolve(
    db: Session, slug: str, *, user: User | None, api_key: ApiKey | None, ip_address: str | None
) -> OrgAccess:
    """Find the organization by slug as seen by the caller and switch the session's context to it.

    Organizations the caller does not belong to are reported as not found, never as forbidden, so slugs
    of other tenants cannot be probed.
    """
    if api_key is not None:
        org = db.get(Organization, api_key.org_id)
        if org is None or org.slug != slug:
            raise NotFound("Organization not found.")
        role = None
    else:
        assert user is not None
        row = db.execute(
            select(Organization, Membership.role)
            .join(Membership, Membership.org_id == Organization.id)
            .where(Organization.slug == slug, Membership.user_id == user.id)
        ).first()
        if row is None:
            raise NotFound("Organization not found.")
        org, role = row
    set_context(db, get_context(db).with_org(org.id))
    return OrgAccess(org=org, role=role, user=user, api_key=api_key, ip_address=ip_address)


_LOCK_ORG = text("SELECT pg_advisory_xact_lock(hashtextextended('almanac.org:' || :org_id, 0))")


def lock_org(db: Session, org_id: uuid.UUID) -> None:
    """Serialize count-then-write checks for one organization until the caller's transaction ends.

    Takes a transaction-scoped advisory lock keyed on a stable 64-bit hash of the organization's ID. Call
    it before counting members, invitations, API keys, runs or owners and writing based on that count,
    so concurrent requests wait for each other instead of all passing the check on the same count.
    """
    db.execute(_LOCK_ORG, {"org_id": str(org_id)})


def month_start(now: datetime | None = None) -> datetime:
    now = now or datetime.now(UTC)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def usage(db: Session, org_id: uuid.UUID) -> dict[str, int]:
    """Current consumption of every limited resource."""
    return {
        "skus": int(
            db.scalar(select(func.count()).select_from(Sku).where(Sku.org_id == org_id, Sku.is_active)) or 0
        ),
        "runs_this_month": int(
            db.scalar(
                select(func.count())
                .select_from(ForecastRun)
                .where(ForecastRun.org_id == org_id, ForecastRun.created_at >= month_start())
            )
            or 0
        ),
        "members": int(
            db.scalar(select(func.count()).select_from(Membership).where(Membership.org_id == org_id)) or 0
        ),
        "pending_invitations": int(
            db.scalar(
                select(func.count())
                .select_from(Invitation)
                .where(
                    Invitation.org_id == org_id,
                    Invitation.accepted_at.is_(None),
                    Invitation.revoked_at.is_(None),
                    Invitation.expires_at > func.now(),
                )
            )
            or 0
        ),
        "api_keys": int(
            db.scalar(
                select(func.count())
                .select_from(ApiKey)
                .where(ApiKey.org_id == org_id, ApiKey.revoked_at.is_(None))
            )
            or 0
        ),
    }


def check_limit(access: OrgAccess, current: int, adding: int, *, limit: int, what: str) -> None:
    if current + adding > limit:
        raise PlanLimitExceeded(
            f"The {access.org.plan} plan allows {limit:,} {what}. Upgrade the plan to add more.",
            details={"limit": limit, "current": current, "requested": adding, "resource": what},
        )
