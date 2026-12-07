"""Accounts: registration, email verification, sign-in with optional TOTP, sessions, password changes,
account deletion.

Sign-in requires a verified email address, and a password reset verifies the address. Together these
defeat account pre-hijacking: someone who registers another person's address never gets a usable account,
and the real owner can take it over with a reset.
"""

from __future__ import annotations

import base64
import secrets
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pyotp
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from almanac.config import Settings
from almanac.db.models import EmailToken, Membership, Organization, RecoveryCode, User
from almanac.db.models import Session as SessionRow
from almanac.db.session import get_context, set_context
from almanac.errors import (
    Conflict,
    EmailNotVerified,
    InvalidInput,
    NotFound,
    PermissionDenied,
    Unauthenticated,
)
from almanac.jobs import queue
from almanac.security import crypto
from almanac.services import audit
from almanac.services.audit import Actor

VERIFY_TTL = timedelta(hours=24)
RESET_TTL = timedelta(minutes=30)
SESSION_TOUCH_INTERVAL = timedelta(minutes=5)
RECOVERY_CODE_COUNT = 10
TOTP_ISSUER = "Almanac"
_TOTP_AAD = b"almanac:totp:"


@dataclass(frozen=True, slots=True)
class IssuedSession:
    """A new session; ``token`` goes into the cookie and is never stored."""

    token: str
    row: SessionRow


def normalize_email(email: str) -> str:
    return email.strip().lower()


def _now() -> datetime:
    return datetime.now(UTC)


def _user_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(User.email == normalize_email(email)))


# --- registration and verification ---------------------------------------------------------------


def register(db: Session, *, email: str, password: str, display_name: str, actor: Actor) -> None:
    """Create an unverified account and queue the verification email.

    The outcome is the same whether or not the address is taken, so the endpoint cannot be used to find
    out who has an account. An existing unverified account gets a fresh verification email; a verified one
    gets a notice instead.
    """
    email = normalize_email(email)
    problem = crypto.password_problem(password, email=email)
    if problem:
        raise InvalidInput(problem, details={"field": "password"})
    existing = _user_by_email(db, email)
    if existing is not None:
        purpose = "account_exists" if existing.email_verified_at else "verify_email"
        queue.enqueue(db, "auth_email", {"user_id": str(existing.id), "purpose": purpose})
        return
    user = User(email=email, display_name=display_name.strip(), password_hash=crypto.hash_password(password))
    db.add(user)
    db.flush()
    queue.enqueue(db, "auth_email", {"user_id": str(user.id), "purpose": "verify_email"})
    audit.record(
        db,
        Actor(user.id, None, actor.ip_address),
        "account.registered",
        target_type="user",
        target_id=user.id,
    )


def issue_email_token(db: Session, user: User, purpose: str) -> str:
    """Create a single-use token for ``purpose``, invalidating earlier unused ones. Called by the job that
    sends the email, so a usable token never sits in the job queue."""
    ttl = VERIFY_TTL if purpose == "verify_email" else RESET_TTL
    now = _now()
    db.execute(
        update(EmailToken)
        .where(EmailToken.user_id == user.id, EmailToken.purpose == purpose, EmailToken.used_at.is_(None))
        .values(used_at=now)
    )
    token = crypto.new_token()
    db.add(
        EmailToken(
            user_id=user.id, purpose=purpose, token_hash=crypto.token_hash(token), expires_at=now + ttl
        )
    )
    return token


def _consume_email_token(db: Session, token: str, purpose: str) -> User:
    row = db.scalar(
        select(EmailToken)
        .where(EmailToken.token_hash == crypto.token_hash(token), EmailToken.purpose == purpose)
        .with_for_update()
    )
    if row is None or row.used_at is not None or row.expires_at <= _now():
        raise InvalidInput("This link is invalid or has expired.")
    row.used_at = _now()
    user = db.get(User, row.user_id)
    if user is None:
        raise InvalidInput("This link is invalid or has expired.")
    return user


def verify_email(db: Session, token: str, *, actor: Actor) -> User:
    user = _consume_email_token(db, token, "verify_email")
    if user.email_verified_at is None:
        user.email_verified_at = _now()
        audit.record(
            db,
            Actor(user.id, None, actor.ip_address),
            "account.email_verified",
            target_type="user",
            target_id=user.id,
        )
    return user


def resend_verification(db: Session, *, email: str) -> None:
    user = _user_by_email(db, email)
    if user is not None and user.email_verified_at is None:
        queue.enqueue(db, "auth_email", {"user_id": str(user.id), "purpose": "verify_email"})


# --- sign-in and sessions ------------------------------------------------------------------------


def login(
    db: Session, settings: Settings, *, email: str, password: str, actor: Actor, user_agent: str | None
) -> IssuedSession:
    user = _user_by_email(db, email)
    if not crypto.verify_password(user.password_hash if user else None, password):
        audit.record(db, Actor(user.id if user else None, None, actor.ip_address), "login.failed")
        raise Unauthenticated("The email or password is incorrect.")
    assert user is not None
    if user.email_verified_at is None:
        raise EmailNotVerified("Confirm your email address before signing in. We can send the link again.")
    if crypto.password_needs_rehash(user.password_hash):
        user.password_hash = crypto.hash_password(password)
    issued = _create_session(
        db, settings, user, mfa_pending=user.totp_enabled_at is not None, actor=actor, user_agent=user_agent
    )
    action = "login.mfa_challenge" if issued.row.mfa_pending else "login.succeeded"
    audit.record(
        db, Actor(user.id, None, actor.ip_address), action, target_type="session", target_id=issued.row.id
    )
    return issued


def _create_session(
    db: Session, settings: Settings, user: User, *, mfa_pending: bool, actor: Actor, user_agent: str | None
) -> IssuedSession:
    token = crypto.new_token()
    now = _now()
    row = SessionRow(
        user_id=user.id,
        token_hash=crypto.token_hash(token),
        mfa_pending=mfa_pending,
        last_seen_at=now,
        expires_at=now + timedelta(days=settings.session_absolute_days),
        ip_address=actor.ip_address,
        user_agent=(user_agent or "")[:256] or None,
    )
    db.add(row)
    db.flush()
    return IssuedSession(token=token, row=row)


def authenticate_session(db: Session, settings: Settings, token: str) -> tuple[SessionRow, User] | None:
    """Return the live session and its user for a cookie token, or None. Expired sessions are deleted."""
    row = db.scalar(select(SessionRow).where(SessionRow.token_hash == crypto.token_hash(token)))
    if row is None:
        return None
    now = _now()
    idle_deadline = row.last_seen_at + timedelta(minutes=settings.session_idle_minutes)
    if row.expires_at <= now or idle_deadline <= now:
        db.delete(row)
        return None
    user = db.get(User, row.user_id)
    if user is None:
        return None
    if now - row.last_seen_at >= SESSION_TOUCH_INTERVAL:
        row.last_seen_at = now
    return row, user


def logout(db: Session, row: SessionRow) -> None:
    db.delete(row)


def list_sessions(db: Session, user: User) -> list[SessionRow]:
    return list(
        db.scalars(
            select(SessionRow).where(SessionRow.user_id == user.id).order_by(SessionRow.last_seen_at.desc())
        )
    )


def revoke_session(db: Session, user: User, session_id: uuid.UUID, *, actor: Actor) -> None:
    row = db.get(SessionRow, session_id)
    if row is None or row.user_id != user.id:
        raise NotFound("Session not found.")
    db.delete(row)
    audit.record(db, actor, "session.revoked", target_type="session", target_id=session_id)


def _revoke_all_sessions(db: Session, user: User, *, keep: uuid.UUID | None = None) -> None:
    statement = delete(SessionRow).where(SessionRow.user_id == user.id)
    if keep is not None:
        statement = statement.where(SessionRow.id != keep)
    db.execute(statement)


# --- passwords -----------------------------------------------------------------------------------


def request_password_reset(db: Session, *, email: str) -> None:
    """Queue a reset email if the account exists. The caller always reports success."""
    user = _user_by_email(db, email)
    if user is not None:
        queue.enqueue(db, "auth_email", {"user_id": str(user.id), "purpose": "reset_password"})


def reset_password(db: Session, *, token: str, new_password: str, actor: Actor) -> None:
    user = _consume_email_token(db, token, "reset_password")
    problem = crypto.password_problem(new_password, email=user.email)
    if problem:
        raise InvalidInput(problem, details={"field": "password"})
    user.password_hash = crypto.hash_password(new_password)
    user.password_changed_at = _now()
    if user.email_verified_at is None:
        user.email_verified_at = _now()
    _revoke_all_sessions(db, user)
    audit.record(
        db, Actor(user.id, None, actor.ip_address), "password.reset", target_type="user", target_id=user.id
    )


def change_password(
    db: Session,
    user: User,
    *,
    current_password: str,
    new_password: str,
    keep_session: uuid.UUID,
    actor: Actor,
) -> None:
    if not crypto.verify_password(user.password_hash, current_password):
        raise PermissionDenied("The current password is incorrect.")
    problem = crypto.password_problem(new_password, email=user.email)
    if problem:
        raise InvalidInput(problem, details={"field": "new_password"})
    user.password_hash = crypto.hash_password(new_password)
    user.password_changed_at = _now()
    _revoke_all_sessions(db, user, keep=keep_session)
    audit.record(db, actor, "password.changed", target_type="user", target_id=user.id)


# --- two-factor authentication -------------------------------------------------------------------


def _totp(settings: Settings, user: User) -> pyotp.TOTP:
    assert user.totp_secret is not None
    secret = crypto.decrypt(
        settings.encryption_key_bytes, user.totp_secret, associated_data=_TOTP_AAD + user.id.bytes
    )
    return pyotp.TOTP(secret.decode())


def _check_totp(settings: Settings, user: User, code: str) -> bool:
    """Accept the current, previous or next 30-second code, each at most once (replay protection)."""
    if not code.isdigit() or len(code) != 6:
        return False
    totp = _totp(settings, user)
    current = int(time.time()) // totp.interval
    for step in (current - 1, current, current + 1):
        if user.totp_last_step is not None and step <= user.totp_last_step:
            continue
        if secrets.compare_digest(totp.generate_otp(step), code):
            user.totp_last_step = step
            return True
    return False


def _use_recovery_code(db: Session, user: User, code: str) -> bool:
    normalized = code.replace("-", "").replace(" ", "").lower()
    row = db.scalar(
        select(RecoveryCode)
        .where(RecoveryCode.user_id == user.id, RecoveryCode.code_hash == crypto.token_hash(normalized))
        .with_for_update()
    )
    if row is None or row.used_at is not None:
        return False
    row.used_at = _now()
    return True


def complete_mfa(
    db: Session, settings: Settings, row: SessionRow, user: User, code: str, *, actor: Actor
) -> IssuedSession:
    """Verify the second factor and rotate the session token (the pre-MFA token stops working)."""
    if not row.mfa_pending or user.totp_enabled_at is None:
        raise InvalidInput("This session is not waiting for a second factor.")
    if not (_check_totp(settings, user, code) or _use_recovery_code(db, user, code)):
        audit.record(db, actor, "login.mfa_failed", target_type="session", target_id=row.id)
        raise Unauthenticated("The code is incorrect.")
    token = crypto.new_token()
    row.token_hash = crypto.token_hash(token)
    row.mfa_pending = False
    row.last_seen_at = _now()
    audit.record(db, actor, "login.succeeded", target_type="session", target_id=row.id, details={"mfa": True})
    return IssuedSession(token=token, row=row)


def begin_totp_setup(db: Session, settings: Settings, user: User) -> tuple[str, str]:
    """Store a new, not yet enabled secret; return it with its otpauth:// URI for the QR code."""
    if user.totp_enabled_at is not None:
        raise Conflict("Two-factor authentication is already on.")
    secret = pyotp.random_base32()
    user.totp_secret = crypto.encrypt(
        settings.encryption_key_bytes, secret.encode(), associated_data=_TOTP_AAD + user.id.bytes
    )
    user.totp_last_step = None
    uri = pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name=TOTP_ISSUER)
    return secret, uri


def enable_totp(db: Session, settings: Settings, user: User, code: str, *, actor: Actor) -> list[str]:
    if user.totp_enabled_at is not None:
        raise Conflict("Two-factor authentication is already on.")
    if user.totp_secret is None:
        raise InvalidInput("Start two-factor setup first.")
    if not _check_totp(settings, user, code):
        raise InvalidInput("The code is incorrect. Check the time on your device and try again.")
    user.totp_enabled_at = _now()
    codes = _replace_recovery_codes(db, user)
    audit.record(db, actor, "mfa.enabled", target_type="user", target_id=user.id)
    return codes


def disable_totp(
    db: Session, settings: Settings, user: User, *, password: str, code: str, actor: Actor
) -> None:
    if user.totp_enabled_at is None:
        raise Conflict("Two-factor authentication is off.")
    if not crypto.verify_password(user.password_hash, password):
        raise PermissionDenied("The password is incorrect.")
    if not (_check_totp(settings, user, code) or _use_recovery_code(db, user, code)):
        raise PermissionDenied("The code is incorrect.")
    user.totp_enabled_at = None
    user.totp_secret = None
    user.totp_last_step = None
    db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    audit.record(db, actor, "mfa.disabled", target_type="user", target_id=user.id)


def regenerate_recovery_codes(
    db: Session, settings: Settings, user: User, *, code: str, actor: Actor
) -> list[str]:
    if user.totp_enabled_at is None:
        raise Conflict("Two-factor authentication is off.")
    if not _check_totp(settings, user, code):
        raise PermissionDenied("The code is incorrect.")
    codes = _replace_recovery_codes(db, user)
    audit.record(db, actor, "mfa.recovery_codes_regenerated", target_type="user", target_id=user.id)
    return codes


def _replace_recovery_codes(db: Session, user: User) -> list[str]:
    db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    codes = []
    for _ in range(RECOVERY_CODE_COUNT):
        raw = base64.b32encode(secrets.token_bytes(5)).decode().lower()  # 40 bits, 8 characters
        db.add(RecoveryCode(user_id=user.id, code_hash=crypto.token_hash(raw)))
        codes.append(f"{raw[:4]}-{raw[4:]}")
    return codes


def remaining_recovery_codes(db: Session, user: User) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(RecoveryCode)
            .where(RecoveryCode.user_id == user.id, RecoveryCode.used_at.is_(None))
        )
        or 0
    )


# --- profile and deletion ------------------------------------------------------------------------


def update_profile(db: Session, user: User, *, display_name: str) -> None:
    name = display_name.strip()
    if not 1 <= len(name) <= 100:
        raise InvalidInput("Use 1 to 100 characters for your name.", details={"field": "display_name"})
    user.display_name = name


def delete_account(db: Session, user: User, *, password: str, actor: Actor) -> list[uuid.UUID]:
    """Delete the account. Organizations where the user is the only member go with it; deletion is refused
    while the user is the only owner of an organization that has other members.

    Returns the IDs of the organizations deleted; a job removes their stored files.
    """
    if not crypto.verify_password(user.password_hash, password):
        raise PermissionDenied("The password is incorrect.")
    memberships = list(db.scalars(select(Membership).where(Membership.user_id == user.id)))
    to_delete: list[uuid.UUID] = []
    for membership in memberships:
        if membership.role != "owner":
            continue
        members = db.execute(
            select(Membership.role, func.count())
            .where(Membership.org_id == membership.org_id)
            .group_by(Membership.role)
        ).all()
        counts = {role: int(count) for role, count in members}
        if counts.get("owner", 0) > 1:
            continue
        if sum(counts.values()) > 1:
            raise Conflict(
                "You are the only owner of an organization with other members. "
                "Make someone else an owner first.",
                details={"org_id": str(membership.org_id)},
            )
        to_delete.append(membership.org_id)
    base = get_context(db)
    for org_id in to_delete:
        set_context(db, base.with_org(org_id))
        org = db.get(Organization, org_id)
        if org is not None:
            db.delete(org)
            db.flush()
            queue.enqueue(db, "purge_org_files", {"org_id": str(org_id)})
    set_context(db, base)
    audit.record(
        db, Actor(None, None, actor.ip_address), "account.deleted", details={"user_id": str(user.id)}
    )
    db.delete(user)
    db.flush()
    return to_delete
