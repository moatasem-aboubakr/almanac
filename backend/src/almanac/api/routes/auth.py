"""Sign-up, sign-in, sessions, passwords, two-factor authentication and account deletion."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, EmailStr, Field

from almanac.api.deps import (
    DbDep,
    Principal,
    SettingsDep,
    UserDep,
    client_ip,
    cookie_names,
    mfa_pending_principal,
)
from almanac.config import Settings
from almanac.errors import Unauthenticated
from almanac.security import crypto, ratelimit
from almanac.services import accounts, orgs
from almanac.services.accounts import IssuedSession
from almanac.services.audit import Actor

router = APIRouter(prefix="/api/v1", tags=["accounts"])

PasswordStr = Annotated[str, Field(min_length=1, max_length=crypto.PASSWORD_MAX_LENGTH)]


class RegisterIn(BaseModel):
    email: EmailStr
    password: PasswordStr
    display_name: Annotated[str, Field(min_length=1, max_length=100)]


class EmailIn(BaseModel):
    email: EmailStr


class LoginIn(BaseModel):
    email: EmailStr
    password: PasswordStr


class VerifyEmailIn(BaseModel):
    token: Annotated[str, Field(min_length=16, max_length=128)]
    password: PasswordStr


class ResetIn(BaseModel):
    token: Annotated[str, Field(min_length=16, max_length=128)]
    password: PasswordStr


class CodeIn(BaseModel):
    code: Annotated[str, Field(min_length=6, max_length=16)]


class ChangePasswordIn(BaseModel):
    current_password: PasswordStr
    new_password: PasswordStr


class ProfileIn(BaseModel):
    display_name: Annotated[str, Field(min_length=1, max_length=100)]


class DisableMfaIn(BaseModel):
    password: PasswordStr
    code: Annotated[str, Field(min_length=6, max_length=16)]


class PasswordIn(BaseModel):
    password: PasswordStr


class Accepted(BaseModel):
    status: str


class OrgSummary(BaseModel):
    slug: str
    name: str
    role: str
    plan: str


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    mfa_enabled: bool
    recovery_codes_remaining: int


class SessionOut(BaseModel):
    user: UserOut
    organizations: list[OrgSummary]
    csrf_token: str


class LoginOut(BaseModel):
    mfa_required: bool
    csrf_token: str


class SessionInfo(BaseModel):
    id: uuid.UUID
    created_at: datetime
    last_seen_at: datetime
    ip_address: str | None
    user_agent: str | None
    current: bool


class MfaSetupOut(BaseModel):
    secret: str
    otpauth_uri: str


class RecoveryCodesOut(BaseModel):
    recovery_codes: list[str]


def _actor(request: Request, principal: Principal | None = None) -> Actor:
    user_id = principal.user.id if principal and principal.user else None
    return Actor(user_id=user_id, api_key_id=None, ip_address=client_ip(request))


def _csrf_for(settings: Settings, token: str) -> str:
    return crypto.csrf_token(settings.secret_key.get_secret_value().encode(), token)


def _set_session_cookies(response: Response, settings: Settings, issued: IssuedSession) -> str:
    session_cookie, csrf_cookie = cookie_names(settings)
    csrf = _csrf_for(settings, issued.token)
    max_age = settings.session_absolute_days * 86400
    response.set_cookie(
        session_cookie,
        issued.token,
        max_age=max_age,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    response.set_cookie(
        csrf_cookie,
        csrf,
        max_age=max_age,
        httponly=False,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    return csrf


def _clear_session_cookies(response: Response, settings: Settings) -> None:
    for name in cookie_names(settings):
        response.delete_cookie(name, path="/", secure=settings.cookie_secure, samesite="lax")


# --- public endpoints ----------------------------------------------------------------------------


@router.post("/auth/register", status_code=status.HTTP_202_ACCEPTED)
def register(body: RegisterIn, request: Request, db: DbDep) -> Accepted:
    ratelimit.hit(db, ratelimit.SIGNUP_PER_IP, client_ip(request) or "unknown")
    accounts.register(
        db, email=body.email, password=body.password, display_name=body.display_name, actor=_actor(request)
    )
    db.commit()
    return Accepted(status="check_email")


@router.post("/auth/verify-email")
def verify_email(body: VerifyEmailIn, request: Request, db: DbDep) -> Accepted:
    ratelimit.hit(db, ratelimit.EMAIL_PER_IP, client_ip(request) or "unknown")
    ratelimit.hit(db, ratelimit.VERIFY_PER_TOKEN, crypto.token_hash(body.token).hex())
    accounts.verify_email(db, body.token, password=body.password, actor=_actor(request))
    db.commit()
    return Accepted(status="verified")


@router.post("/auth/resend-verification", status_code=status.HTTP_202_ACCEPTED)
def resend_verification(body: EmailIn, request: Request, db: DbDep) -> Accepted:
    ratelimit.hit(db, ratelimit.EMAIL_PER_IP, client_ip(request) or "unknown")
    ratelimit.hit(db, ratelimit.EMAIL_PER_ADDRESS, accounts.normalize_email(body.email))
    accounts.resend_verification(db, email=body.email)
    db.commit()
    return Accepted(status="check_email")


@router.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response, db: DbDep, settings: SettingsDep) -> LoginOut:
    ratelimit.hit(db, ratelimit.LOGIN_PER_IP, client_ip(request) or "unknown")
    ratelimit.hit(db, ratelimit.LOGIN_PER_ACCOUNT, accounts.normalize_email(body.email))
    try:
        issued = accounts.login(
            db,
            settings,
            email=body.email,
            password=body.password,
            actor=_actor(request),
            user_agent=request.headers.get("user-agent"),
        )
    except Unauthenticated:
        db.commit()  # keep the audit record of the failed attempt
        raise
    db.commit()
    csrf = _set_session_cookies(response, settings, issued)
    return LoginOut(mfa_required=issued.row.mfa_pending, csrf_token=csrf)


@router.post("/auth/login/mfa")
def login_mfa(
    body: CodeIn,
    request: Request,
    response: Response,
    db: DbDep,
    settings: SettingsDep,
    principal: Annotated[Principal, Depends(mfa_pending_principal)],
) -> LoginOut:
    assert principal.session is not None
    assert principal.user is not None
    ratelimit.hit(db, ratelimit.MFA_PER_SESSION, str(principal.session.id))
    ratelimit.hit(db, ratelimit.MFA_PER_USER, str(principal.user.id))
    try:
        issued = accounts.complete_mfa(
            db,
            settings,
            principal.session,
            principal.user,
            body.code.strip(),
            actor=_actor(request, principal),
        )
    except Unauthenticated:
        db.commit()
        raise
    db.commit()
    csrf = _set_session_cookies(response, settings, issued)
    return LoginOut(mfa_required=False, csrf_token=csrf)


@router.post("/auth/password/forgot", status_code=status.HTTP_202_ACCEPTED)
def forgot_password(body: EmailIn, request: Request, db: DbDep) -> Accepted:
    ratelimit.hit(db, ratelimit.EMAIL_PER_IP, client_ip(request) or "unknown")
    ratelimit.hit(db, ratelimit.EMAIL_PER_ADDRESS, accounts.normalize_email(body.email))
    accounts.request_password_reset(db, email=body.email)
    db.commit()
    return Accepted(status="check_email")


@router.post("/auth/password/reset")
def reset_password(body: ResetIn, request: Request, db: DbDep) -> Accepted:
    ratelimit.hit(db, ratelimit.EMAIL_PER_IP, client_ip(request) or "unknown")
    accounts.reset_password(db, token=body.token, new_password=body.password, actor=_actor(request))
    db.commit()
    return Accepted(status="password_reset")


# --- signed-in endpoints -------------------------------------------------------------------------


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(response: Response, db: DbDep, settings: SettingsDep, principal: UserDep) -> None:
    assert principal.session is not None
    accounts.logout(db, principal.session)
    db.commit()
    _clear_session_cookies(response, settings)


@router.get("/auth/session")
def session(db: DbDep, settings: SettingsDep, principal: UserDep) -> SessionOut:
    assert principal.user is not None
    assert principal.session_token is not None
    user = principal.user
    memberships = orgs.list_for_user(db, user)
    db.commit()
    return SessionOut(
        user=UserOut(
            id=user.id,
            email=user.email,
            display_name=user.display_name,
            mfa_enabled=user.totp_enabled_at is not None,
            recovery_codes_remaining=accounts.remaining_recovery_codes(db, user),
        ),
        organizations=[
            OrgSummary(slug=o.slug, name=o.name, role=role, plan=o.plan) for o, role in memberships
        ],
        csrf_token=_csrf_for(settings, principal.session_token),
    )


@router.patch("/account")
def update_profile(body: ProfileIn, db: DbDep, principal: UserDep) -> Accepted:
    assert principal.user is not None
    accounts.update_profile(db, principal.user, display_name=body.display_name)
    db.commit()
    return Accepted(status="updated")


@router.post("/account/password")
def change_password(body: ChangePasswordIn, request: Request, db: DbDep, principal: UserDep) -> Accepted:
    assert principal.user is not None
    assert principal.session is not None
    accounts.change_password(
        db,
        principal.user,
        current_password=body.current_password,
        new_password=body.new_password,
        keep_session=principal.session.id,
        actor=_actor(request, principal),
    )
    db.commit()
    return Accepted(status="password_changed")


@router.get("/account/sessions")
def list_sessions(db: DbDep, principal: UserDep) -> list[SessionInfo]:
    assert principal.user is not None
    assert principal.session is not None
    rows = accounts.list_sessions(db, principal.user)
    return [
        SessionInfo(
            id=r.id,
            created_at=r.created_at,
            last_seen_at=r.last_seen_at,
            ip_address=r.ip_address,
            user_agent=r.user_agent,
            current=r.id == principal.session.id,
        )
        for r in rows
    ]


@router.delete("/account/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_session(session_id: uuid.UUID, request: Request, db: DbDep, principal: UserDep) -> None:
    assert principal.user is not None
    accounts.revoke_session(db, principal.user, session_id, actor=_actor(request, principal))
    db.commit()


@router.post("/account/mfa/setup")
def mfa_setup(db: DbDep, settings: SettingsDep, principal: UserDep) -> MfaSetupOut:
    assert principal.user is not None
    secret, uri = accounts.begin_totp_setup(db, settings, principal.user)
    db.commit()
    return MfaSetupOut(secret=secret, otpauth_uri=uri)


@router.post("/account/mfa/enable")
def mfa_enable(
    body: CodeIn, request: Request, db: DbDep, settings: SettingsDep, principal: UserDep
) -> RecoveryCodesOut:
    assert principal.user is not None
    ratelimit.hit(db, ratelimit.MFA_PER_USER, str(principal.user.id))
    codes = accounts.enable_totp(
        db, settings, principal.user, body.code.strip(), actor=_actor(request, principal)
    )
    db.commit()
    return RecoveryCodesOut(recovery_codes=codes)


@router.post("/account/mfa/disable")
def mfa_disable(
    body: DisableMfaIn, request: Request, db: DbDep, settings: SettingsDep, principal: UserDep
) -> Accepted:
    assert principal.user is not None
    ratelimit.hit(db, ratelimit.MFA_PER_USER, str(principal.user.id))
    accounts.disable_totp(
        db,
        settings,
        principal.user,
        password=body.password,
        code=body.code.strip(),
        actor=_actor(request, principal),
    )
    db.commit()
    return Accepted(status="mfa_disabled")


@router.post("/account/mfa/recovery-codes")
def mfa_recovery_codes(
    body: CodeIn, request: Request, db: DbDep, settings: SettingsDep, principal: UserDep
) -> RecoveryCodesOut:
    assert principal.user is not None
    ratelimit.hit(db, ratelimit.MFA_PER_USER, str(principal.user.id))
    codes = accounts.regenerate_recovery_codes(
        db, settings, principal.user, code=body.code.strip(), actor=_actor(request, principal)
    )
    db.commit()
    return RecoveryCodesOut(recovery_codes=codes)


@router.post("/account/delete", status_code=status.HTTP_204_NO_CONTENT)
def delete_account(
    body: PasswordIn,
    request: Request,
    response: Response,
    db: DbDep,
    settings: SettingsDep,
    principal: UserDep,
) -> None:
    assert principal.user is not None
    accounts.delete_account(db, principal.user, password=body.password, actor=_actor(request, principal))
    db.commit()
    _clear_session_cookies(response, settings)
