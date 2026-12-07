"""Organizations, members, invitations, API keys and the audit log."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select

from almanac.api.deps import DbDep, OrgDep, UserDep, client_ip
from almanac.db.models import AuditEvent, User
from almanac.services import api_keys, orgs
from almanac.services.access import OrgAccess, Permission, usage
from almanac.services.audit import Actor

router = APIRouter(prefix="/api/v1", tags=["organizations"])


class OrgCreateIn(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=100)]


class OrgUpdateIn(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    default_service_level: Annotated[Decimal, Field(ge=Decimal("0.5"), le=Decimal("0.999"))] | None = None
    default_lead_time_weeks: Annotated[int, Field(ge=0, le=52)] | None = None
    default_review_period_weeks: Annotated[int, Field(ge=1, le=12)] | None = None
    forecast_horizon_weeks: Annotated[int, Field(ge=4, le=26)] | None = None
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] | None = None


class OrgDeleteIn(BaseModel):
    confirm_slug: str


class LimitsOut(BaseModel):
    max_skus: int
    runs_per_month: int
    max_members: int
    max_api_keys: int


class OrgOut(BaseModel):
    id: uuid.UUID
    slug: str
    name: str
    plan: str
    billing_status: str
    role: str | None
    permissions: list[str]
    default_service_level: float
    default_lead_time_weeks: int
    default_review_period_weeks: int
    forecast_horizon_weeks: int
    currency: str
    limits: LimitsOut
    usage: dict[str, int]
    created_at: datetime


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    display_name: str
    role: str
    joined_at: datetime


class RoleIn(BaseModel):
    role: Literal["owner", "admin", "analyst", "viewer"]


class InviteIn(BaseModel):
    email: EmailStr
    role: Literal["admin", "analyst", "viewer"]


class InvitationOut(BaseModel):
    id: uuid.UUID
    email: str
    role: str
    created_at: datetime
    expires_at: datetime


class InvitationTokenIn(BaseModel):
    token: Annotated[str, Field(min_length=16, max_length=128)]


class InvitationPreviewOut(BaseModel):
    org_name: str
    role: str
    email: str
    expires_at: datetime


class ApiKeyIn(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=60)]
    scope: Literal["read", "write"]
    expires_in_days: Annotated[int, Field(ge=1, le=730)] | None = None


class ApiKeyOut(BaseModel):
    id: uuid.UUID
    name: str
    prefix: str
    scope: str
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime | None
    revoked_at: datetime | None


class ApiKeyCreatedOut(ApiKeyOut):
    secret: str


class AuditEventOut(BaseModel):
    id: uuid.UUID
    action: str
    actor_user_id: uuid.UUID | None
    actor_email: str | None
    actor_api_key_id: uuid.UUID | None
    target_type: str | None
    target_id: str | None
    ip_address: str | None
    details: dict[str, Any]
    created_at: datetime


def org_out(db: DbDep, access: OrgAccess) -> OrgOut:
    org = access.org
    limits = access.limits
    return OrgOut(
        id=org.id,
        slug=org.slug,
        name=org.name,
        plan=org.plan,
        billing_status=org.billing_status,
        role=access.role,
        permissions=sorted(p.value for p in access.permissions),
        default_service_level=float(org.default_service_level),
        default_lead_time_weeks=org.default_lead_time_weeks,
        default_review_period_weeks=org.default_review_period_weeks,
        forecast_horizon_weeks=org.forecast_horizon_weeks,
        currency=org.currency,
        limits=LimitsOut(
            max_skus=limits.max_skus,
            runs_per_month=limits.runs_per_month,
            max_members=limits.max_members,
            max_api_keys=limits.max_api_keys,
        ),
        usage=usage(db, org.id),
        created_at=org.created_at,
    )


def _key_out(key: Any) -> ApiKeyOut:
    return ApiKeyOut(
        id=key.id,
        name=key.name,
        prefix=key.prefix,
        scope=key.scope,
        created_at=key.created_at,
        last_used_at=key.last_used_at,
        expires_at=key.expires_at,
        revoked_at=key.revoked_at,
    )


# --- organizations -------------------------------------------------------------------------------


@router.post("/orgs", status_code=status.HTTP_201_CREATED)
def create_org(body: OrgCreateIn, request: Request, db: DbDep, principal: UserDep) -> dict[str, str]:
    assert principal.user is not None
    actor = Actor(user_id=principal.user.id, ip_address=client_ip(request))
    org = orgs.create(db, principal.user, name=body.name, actor=actor)
    db.commit()
    return {"slug": org.slug}


@router.get("/orgs/{slug}")
def get_org(db: DbDep, access: OrgDep) -> OrgOut:
    access.require(Permission.READ)
    return org_out(db, access)


@router.patch("/orgs/{slug}")
def update_org(body: OrgUpdateIn, db: DbDep, access: OrgDep) -> OrgOut:
    orgs.update_settings(db, access, **body.model_dump(exclude_none=True))
    db.commit()
    return org_out(db, access)


@router.post("/orgs/{slug}/delete", status_code=status.HTTP_204_NO_CONTENT)
def delete_org(body: OrgDeleteIn, db: DbDep, access: OrgDep) -> None:
    orgs.delete(db, access, confirm_slug=body.confirm_slug)
    db.commit()


# --- members and invitations ---------------------------------------------------------------------


@router.get("/orgs/{slug}/members")
def list_members(db: DbDep, access: OrgDep) -> list[MemberOut]:
    return [
        MemberOut(
            user_id=m.user_id, email=m.email, display_name=m.display_name, role=m.role, joined_at=m.joined_at
        )
        for m in orgs.list_members(db, access)
    ]


@router.patch("/orgs/{slug}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def change_role(user_id: uuid.UUID, body: RoleIn, db: DbDep, access: OrgDep) -> None:
    orgs.change_role(db, access, user_id, body.role)
    db.commit()


@router.delete("/orgs/{slug}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(user_id: uuid.UUID, db: DbDep, access: OrgDep) -> None:
    orgs.remove_member(db, access, user_id)
    db.commit()


@router.get("/orgs/{slug}/invitations")
def list_invitations(db: DbDep, access: OrgDep) -> list[InvitationOut]:
    return [
        InvitationOut(id=i.id, email=i.email, role=i.role, created_at=i.created_at, expires_at=i.expires_at)
        for i in orgs.list_invitations(db, access)
    ]


@router.post("/orgs/{slug}/invitations", status_code=status.HTTP_201_CREATED)
def invite(body: InviteIn, db: DbDep, access: OrgDep) -> InvitationOut:
    invitation = orgs.invite(db, access, email=body.email, role=body.role)
    db.commit()
    return InvitationOut(
        id=invitation.id,
        email=invitation.email,
        role=invitation.role,
        created_at=invitation.created_at,
        expires_at=invitation.expires_at,
    )


@router.delete("/orgs/{slug}/invitations/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_invitation(invitation_id: uuid.UUID, db: DbDep, access: OrgDep) -> None:
    orgs.revoke_invitation(db, access, invitation_id)
    db.commit()


@router.post("/invitations/preview")
def preview_invitation(body: InvitationTokenIn, db: DbDep) -> InvitationPreviewOut:
    preview = orgs.preview_invitation(db, body.token)
    return InvitationPreviewOut(
        org_name=preview.org_name, role=preview.role, email=preview.email, expires_at=preview.expires_at
    )


@router.post("/invitations/accept")
def accept_invitation(
    body: InvitationTokenIn, request: Request, db: DbDep, principal: UserDep
) -> dict[str, str]:
    assert principal.user is not None
    actor = Actor(user_id=principal.user.id, ip_address=client_ip(request))
    org = orgs.accept_invitation(db, principal.user, body.token, actor=actor)
    db.commit()
    return {"slug": org.slug}


# --- API keys ------------------------------------------------------------------------------------


@router.get("/orgs/{slug}/api-keys")
def list_api_keys(db: DbDep, access: OrgDep) -> list[ApiKeyOut]:
    return [_key_out(k) for k in api_keys.list_keys(db, access)]


@router.post("/orgs/{slug}/api-keys", status_code=status.HTTP_201_CREATED)
def create_api_key(body: ApiKeyIn, db: DbDep, access: OrgDep) -> ApiKeyCreatedOut:
    created = api_keys.create(
        db, access, name=body.name, scope=body.scope, expires_in_days=body.expires_in_days
    )
    db.commit()
    return ApiKeyCreatedOut(**_key_out(created.key).model_dump(), secret=created.secret)


@router.delete("/orgs/{slug}/api-keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_api_key(key_id: uuid.UUID, db: DbDep, access: OrgDep) -> None:
    api_keys.revoke(db, access, key_id)
    db.commit()


# --- audit log -----------------------------------------------------------------------------------


@router.get("/orgs/{slug}/audit")
def audit_log(
    db: DbDep,
    access: OrgDep,
    before: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[AuditEventOut]:
    access.require(Permission.VIEW_AUDIT)
    query = (
        select(AuditEvent, User.email)
        .outerjoin(User, User.id == AuditEvent.actor_user_id)
        .where(AuditEvent.org_id == access.org.id)
        .order_by(AuditEvent.created_at.desc())
        .limit(limit)
    )
    if before is not None:
        query = query.where(AuditEvent.created_at < before)
    return [
        AuditEventOut(
            id=e.id,
            action=e.action,
            actor_user_id=e.actor_user_id,
            actor_email=email,
            actor_api_key_id=e.actor_api_key_id,
            target_type=e.target_type,
            target_id=e.target_id,
            ip_address=e.ip_address,
            details=e.details,
            created_at=e.created_at,
        )
        for e, email in db.execute(query).all()
    ]
