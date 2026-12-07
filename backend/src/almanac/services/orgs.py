"""Organizations, members and invitations."""

from __future__ import annotations

import re
import secrets
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from almanac.db.models import Invitation, Membership, Organization, User
from almanac.db.session import get_context, set_context
from almanac.errors import (
    Conflict,
    EmailNotVerified,
    InvalidInput,
    NotFound,
    PermissionDenied,
    PlanLimitExceeded,
)
from almanac.jobs import queue
from almanac.security import crypto, ratelimit
from almanac.services import audit, billing
from almanac.services.access import (
    PLAN_LIMITS,
    ROLE_RANK,
    OrgAccess,
    Permission,
    check_limit,
    lock_org,
    usage,
)
from almanac.services.accounts import normalize_email
from almanac.services.audit import Actor

INVITATION_TTL = timedelta(days=7)
MAX_OWNED_ORGS = 20
ORGS_CREATED_PER_USER = ratelimit.Limit("org-create-user", 5, timedelta(hours=1))
_SLUG_CLEAN = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True, slots=True)
class MemberView:
    user_id: uuid.UUID
    email: str
    display_name: str
    role: str
    joined_at: datetime


@dataclass(frozen=True, slots=True)
class InvitationPreview:
    org_name: str
    role: str
    email: str
    expires_at: datetime


def _slug_base(name: str) -> str:
    base = _SLUG_CLEAN.sub("-", name.lower()).strip("-")[:30].strip("-")
    return base if len(base) >= 3 else f"org-{base}".strip("-")


def create(db: Session, user: User, *, name: str, actor: Actor) -> Organization:
    if user.email_verified_at is None:
        raise EmailNotVerified("Confirm your email address before creating an organization.")
    name = name.strip()
    if not 1 <= len(name) <= 100:
        raise InvalidInput("Use 1 to 100 characters for the name.", details={"field": "name"})
    owned = db.scalar(
        select(func.count())
        .select_from(Membership)
        .where(Membership.user_id == user.id, Membership.role == "owner")
    )
    if int(owned or 0) >= MAX_OWNED_ORGS:
        raise Conflict(
            f"You already own {MAX_OWNED_ORGS} organizations, the most one account can own. Delete one you"
            " no longer need, or make someone else its owner and leave it, before creating another.",
            details={"limit": MAX_OWNED_ORGS},
        )
    ratelimit.hit(db, ORGS_CREATED_PER_USER, str(user.id))
    base = _slug_base(name)
    slug = base
    for _ in range(5):
        taken = db.scalar(select(func.count()).select_from(Organization).where(Organization.slug == slug))
        if not taken:
            break
        slug = f"{base}-{secrets.token_hex(3)}"
    org = Organization(id=uuid.uuid4(), name=name, slug=slug)
    set_context(db, get_context(db).with_org(org.id))
    db.add(org)
    db.flush()
    db.add(Membership(org_id=org.id, user_id=user.id, role="owner"))
    audit.record(db, actor, "org.created", org_id=org.id, target_type="organization", target_id=org.id)
    db.flush()
    return org


def list_for_user(db: Session, user: User) -> list[tuple[Organization, str]]:
    rows = db.execute(
        select(Organization, Membership.role)
        .join(Membership, Membership.org_id == Organization.id)
        .where(Membership.user_id == user.id)
        .order_by(Organization.name)
    ).all()
    return [(org, role) for org, role in rows]


_SETTING_RULES: dict[str, tuple[Callable[[Any], bool], str]] = {
    "name": (lambda v: 1 <= len(v.strip()) <= 100, "Use 1 to 100 characters for the name."),
    "default_service_level": (
        lambda v: Decimal("0.5") <= v <= Decimal("0.999"),
        "Service level must be between 50% and 99.9%.",
    ),
    "default_lead_time_weeks": (lambda v: 0 <= v <= 52, "Lead time must be 0 to 52 weeks."),
    "default_review_period_weeks": (lambda v: 1 <= v <= 12, "Review period must be 1 to 12 weeks."),
    "forecast_horizon_weeks": (lambda v: 4 <= v <= 26, "Horizon must be 4 to 26 weeks."),
    "currency": (lambda v: re.fullmatch(r"[A-Z]{3}", v) is not None, "Use a three-letter ISO currency code."),
}


def update_settings(db: Session, access: OrgAccess, **changes: Any) -> Organization:
    """Apply validated changes to the organization's name and planning defaults."""
    access.require(Permission.MANAGE_SETTINGS)
    org = access.org
    unknown = set(changes) - set(_SETTING_RULES)
    if unknown:
        raise InvalidInput(f"Unknown settings: {sorted(unknown)}")
    for field, value in changes.items():
        valid, message = _SETTING_RULES[field]
        if not valid(value):
            raise InvalidInput(message, details={"field": field})
    if "name" in changes:
        changes["name"] = changes["name"].strip()
    for field, value in changes.items():
        setattr(org, field, value)
    if changes:
        audit.record(
            db,
            access.actor,
            "org.settings_changed",
            org_id=org.id,
            details={k: str(v) for k, v in changes.items()},
        )
    return org


def delete(db: Session, access: OrgAccess, *, confirm_slug: str) -> None:
    access.require(Permission.DELETE_ORG)
    if confirm_slug != access.org.slug:
        raise InvalidInput("Type the organization's slug to confirm.", details={"field": "confirm_slug"})
    org_id, slug, name = access.org.id, access.org.slug, access.org.name
    billing.cancel_subscription_for_deleted_org(db, access.org)
    queue.enqueue(db, "purge_org_files", {"org_id": str(org_id)})
    db.delete(access.org)
    db.flush()
    audit.record(db, access.actor, "org.deleted", details={"org_id": str(org_id), "slug": slug, "name": name})


# --- members -------------------------------------------------------------------------------------


def list_members(db: Session, access: OrgAccess) -> list[MemberView]:
    access.require(Permission.READ)
    rows = db.execute(
        select(User.id, User.email, User.display_name, Membership.role, Membership.created_at)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.org_id == access.org.id)
        .order_by(Membership.created_at)
    ).all()
    return [MemberView(*row) for row in rows]


def _membership(db: Session, access: OrgAccess, user_id: uuid.UUID) -> Membership:
    membership = db.get(Membership, (access.org.id, user_id))
    if membership is None:
        raise NotFound("Member not found.")
    return membership


def _owner_count(db: Session, org_id: uuid.UUID) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(Membership)
            .where(Membership.org_id == org_id, Membership.role == "owner")
        )
        or 0
    )


def change_role(db: Session, access: OrgAccess, user_id: uuid.UUID, role: str) -> None:
    """Admins manage analysts and viewers; only owners grant or remove the owner and admin roles."""
    access.require(Permission.MANAGE_MEMBERS)
    if role not in ROLE_RANK:
        raise InvalidInput("Unknown role.", details={"field": "role"})
    lock_org(db, access.org.id)
    membership = _membership(db, access, user_id)
    is_owner = access.role == "owner"
    touches_privileged = role in ("owner", "admin") or membership.role in ("owner", "admin")
    if touches_privileged and not is_owner:
        raise PermissionDenied("Only an owner can grant or change the owner and admin roles.")
    if membership.role == "owner" and role != "owner" and _owner_count(db, access.org.id) <= 1:
        raise Conflict("An organization needs at least one owner.")
    old = membership.role
    membership.role = role
    audit.record(
        db,
        access.actor,
        "member.role_changed",
        org_id=access.org.id,
        target_type="user",
        target_id=user_id,
        details={"from": old, "to": role},
    )


def remove_member(db: Session, access: OrgAccess, user_id: uuid.UUID) -> None:
    is_self = access.user is not None and access.user.id == user_id
    if not is_self:
        access.require(Permission.MANAGE_MEMBERS)
    lock_org(db, access.org.id)
    membership = _membership(db, access, user_id)
    if not is_self and membership.role in ("owner", "admin") and access.role != "owner":
        raise PermissionDenied("Only an owner can remove an owner or admin.")
    if membership.role == "owner" and _owner_count(db, access.org.id) <= 1:
        raise Conflict("An organization needs at least one owner. Make someone else an owner first.")
    db.delete(membership)
    audit.record(
        db,
        access.actor,
        "member.left" if is_self else "member.removed",
        org_id=access.org.id,
        target_type="user",
        target_id=user_id,
    )


# --- invitations ---------------------------------------------------------------------------------


def invite(db: Session, access: OrgAccess, *, email: str, role: str) -> Invitation:
    access.require(Permission.MANAGE_MEMBERS)
    if role not in ("admin", "analyst", "viewer"):
        raise InvalidInput("Invite as admin, analyst or viewer.", details={"field": "role"})
    if role == "admin" and access.role != "owner":
        raise PermissionDenied("Only an owner can invite admins.")
    email = normalize_email(email)
    lock_org(db, access.org.id)
    already_member = db.scalar(
        select(func.count())
        .select_from(Membership)
        .join(User, User.id == Membership.user_id)
        .where(Membership.org_id == access.org.id, User.email == email)
    )
    if already_member:
        raise Conflict("This person is already a member.")
    open_invitation = db.scalar(
        select(Invitation).where(
            Invitation.org_id == access.org.id,
            Invitation.email == email,
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
        )
    )
    if open_invitation is not None:
        if open_invitation.expires_at > datetime.now(UTC):
            raise Conflict("An invitation to this address is already pending.")
        open_invitation.revoked_at = datetime.now(UTC)
        db.flush()
    current = usage(db, access.org.id)
    check_limit(
        access,
        current["members"] + current["pending_invitations"],
        1,
        limit=access.limits.max_members,
        what="members",
    )
    invitation = Invitation(
        org_id=access.org.id,
        email=email,
        role=role,
        # The email job replaces this with the hash of the token it sends; until then no token matches.
        token_hash=crypto.token_hash(crypto.new_token()),
        invited_by=access.user.id if access.user else None,
        expires_at=datetime.now(UTC) + INVITATION_TTL,
    )
    db.add(invitation)
    db.flush()
    queue.enqueue(db, "invitation_email", {"invitation_id": str(invitation.id)}, org_id=access.org.id)
    audit.record(
        db,
        access.actor,
        "invitation.created",
        org_id=access.org.id,
        target_type="invitation",
        target_id=invitation.id,
        details={"email": email, "role": role},
    )
    return invitation


def list_invitations(db: Session, access: OrgAccess) -> list[Invitation]:
    access.require(Permission.MANAGE_MEMBERS)
    return list(
        db.scalars(
            select(Invitation)
            .where(
                Invitation.org_id == access.org.id,
                Invitation.accepted_at.is_(None),
                Invitation.revoked_at.is_(None),
            )
            .order_by(Invitation.created_at.desc())
        )
    )


def revoke_invitation(db: Session, access: OrgAccess, invitation_id: uuid.UUID) -> None:
    access.require(Permission.MANAGE_MEMBERS)
    invitation = db.get(Invitation, invitation_id)
    if (
        invitation is None
        or invitation.org_id != access.org.id
        or invitation.revoked_at
        or invitation.accepted_at
    ):
        raise NotFound("Invitation not found.")
    invitation.revoked_at = datetime.now(UTC)
    audit.record(
        db,
        access.actor,
        "invitation.revoked",
        org_id=access.org.id,
        target_type="invitation",
        target_id=invitation_id,
    )


def _open_invitation_by_token(db: Session, token: str) -> Invitation:
    token_hash = crypto.token_hash(token)
    set_context(db, get_context(db).with_invite_token(token_hash.hex()))
    invitation = db.scalar(select(Invitation).where(Invitation.token_hash == token_hash))
    now = datetime.now(UTC)
    if invitation is None or invitation.accepted_at or invitation.revoked_at or invitation.expires_at <= now:
        raise NotFound("This invitation is invalid or has expired.")
    return invitation


def preview_invitation(db: Session, token: str) -> InvitationPreview:
    invitation = _open_invitation_by_token(db, token)
    set_context(db, get_context(db).with_org(invitation.org_id))
    org = db.get(Organization, invitation.org_id)
    if org is None:
        raise NotFound("This invitation is invalid or has expired.")
    return InvitationPreview(
        org_name=org.name, role=invitation.role, email=invitation.email, expires_at=invitation.expires_at
    )


def _check_member_seat(db: Session, org: Organization) -> None:
    """The member limit of the organization's current plan, checked again when someone joins: the plan may
    have changed since the invitation was sent. Call with the organization locked."""
    limit = PLAN_LIMITS[org.plan].max_members
    members = int(
        db.scalar(select(func.count()).select_from(Membership).where(Membership.org_id == org.id)) or 0
    )
    if members + 1 > limit:
        raise PlanLimitExceeded(
            f"{org.name} has reached the {limit:,} members its {org.plan} plan allows. Ask an owner to"
            " upgrade the plan or remove a member, then accept the invitation again.",
            details={"limit": limit, "current": members, "requested": 1, "resource": "members"},
        )


def accept_invitation(db: Session, user: User, token: str, *, actor: Actor) -> Organization:
    invitation = _open_invitation_by_token(db, token)
    if invitation.email != user.email:
        raise PermissionDenied("This invitation was sent to a different email address.")
    if user.email_verified_at is None:
        raise EmailNotVerified("Confirm your email address before joining an organization.")
    set_context(db, get_context(db).with_org(invitation.org_id))
    lock_org(db, invitation.org_id)
    org = db.get(Organization, invitation.org_id)
    if org is None:
        raise NotFound("This invitation is invalid or has expired.")
    if db.get(Membership, (org.id, user.id)) is None:
        _check_member_seat(db, org)
        db.add(Membership(org_id=org.id, user_id=user.id, role=invitation.role))
    invitation.accepted_at = datetime.now(UTC)
    audit.record(
        db,
        actor,
        "invitation.accepted",
        org_id=org.id,
        target_type="invitation",
        target_id=invitation.id,
        details={"role": invitation.role},
    )
    db.flush()
    return org
