"""Email jobs. Tokens are created here, at send time, so a usable link never sits in the job queue: the
payload holds only IDs. A token is committed before the message is sent; if sending fails, the retry
issues a new token and the unsent one is simply never used."""

from __future__ import annotations

import smtplib
import uuid

from sqlalchemy.orm import Session

from almanac.config import Settings
from almanac.db.models import Invitation, Organization, User
from almanac.db.session import DbContext, session_scope
from almanac.jobs.queue import ClaimedJob
from almanac.jobs.worker import Handler, JobContext, Retryable
from almanac.mail import Email, Mailer, get_mailer, invitation_email, password_reset_email, verification_email
from almanac.security import crypto
from almanac.services import accounts


def _send(mailer: Mailer, email: Email) -> None:
    try:
        mailer.send(email)
    except (smtplib.SMTPException, OSError) as exc:
        raise Retryable(f"mail server error: {exc}") from exc


def _account_exists_email(to: str, public_url: str) -> Email:
    return Email(
        to=to,
        subject="You already have an Almanac account",
        text=(
            "Someone tried to create an Almanac account with this address, which already has one.\n\n"
            f"Sign in: {public_url}/sign-in\nForgot your password? {public_url}/forgot-password\n\n"
            "If it was not you, you can ignore this message.\n"
        ),
    )


def handlers(settings: Settings) -> dict[str, Handler]:
    mailer = get_mailer(settings)

    def auth_email(job: ClaimedJob, context: JobContext) -> bool:
        user_id = uuid.UUID(job.payload["user_id"])
        purpose = job.payload["purpose"]
        message: Email | None = None
        with session_scope(DbContext(user_id=user_id)) as db:
            user = db.get(User, user_id)
            if user is None:
                return False
            if purpose == "verify_email" and user.email_verified_at is None:
                token = accounts.issue_email_token(db, user, "verify_email")
                message = verification_email(user.email, f"{settings.public_url}/verify-email?token={token}")
            elif purpose == "reset_password":
                token = accounts.issue_email_token(db, user, "reset_password")
                message = password_reset_email(
                    user.email, f"{settings.public_url}/reset-password?token={token}"
                )
            elif purpose == "account_exists":
                message = _account_exists_email(user.email, settings.public_url)
        if message is not None:
            context.check()
            _send(mailer, message)
        return False

    def invitation(job: ClaimedJob, context: JobContext) -> bool:
        invitation_id = uuid.UUID(job.payload["invitation_id"])
        with session_scope(DbContext(org_id=job.org_id)) as db:
            message = _prepare_invitation(db, settings, invitation_id)
        if message is not None:
            context.check()
            _send(mailer, message)
        return False

    return {"auth_email": auth_email, "invitation_email": invitation}


def _prepare_invitation(db: Session, settings: Settings, invitation_id: uuid.UUID) -> Email | None:
    item = db.get(Invitation, invitation_id)
    if item is None or item.accepted_at is not None or item.revoked_at is not None:
        return None
    org = db.get(Organization, item.org_id)
    inviter = db.get(User, item.invited_by) if item.invited_by else None
    if org is None:
        return None
    token = crypto.new_token()
    item.token_hash = crypto.token_hash(token)
    return invitation_email(
        item.email,
        f"{settings.public_url}/invitations/accept?token={token}",
        org_name=org.name,
        inviter=inviter.display_name if inviter else "A teammate",
        role=item.role,
    )
