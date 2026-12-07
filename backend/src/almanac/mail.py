"""Outgoing email. Messages are sent from background jobs so a slow or failing mail server never blocks
a request; the ``console`` backend (development and tests only) logs messages and keeps them in memory."""

from __future__ import annotations

import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import make_msgid
from typing import Protocol

import structlog

from almanac.config import Settings

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Email:
    to: str
    subject: str
    text: str


class Mailer(Protocol):
    def send(self, email: Email) -> None: ...


@dataclass(slots=True)
class ConsoleMailer:
    outbox: list[Email] = field(default_factory=list)

    def send(self, email: Email) -> None:
        self.outbox.append(email)
        log.info("mail.console", to=email.to, subject=email.subject)


@dataclass(frozen=True, slots=True)
class SmtpMailer:
    host: str
    port: int
    sender: str
    username: str | None
    password: str | None
    starttls: bool
    implicit_tls: bool = False
    timeout: float = 10.0

    def send(self, email: Email) -> None:
        message = EmailMessage()
        message["From"] = self.sender
        message["To"] = email.to
        message["Subject"] = email.subject
        message["Message-ID"] = make_msgid(domain=self.sender.rsplit("@", 1)[-1].rstrip(">"))
        message.set_content(email.text)
        # Both TLS modes verify the relay's certificate and host name before credentials or mail are sent.
        context = ssl.create_default_context()
        smtp = (
            smtplib.SMTP_SSL(self.host, self.port, timeout=self.timeout, context=context)
            if self.implicit_tls
            else smtplib.SMTP(self.host, self.port, timeout=self.timeout)
        )
        with smtp:
            if self.starttls:
                smtp.starttls(context=context)
            if self.username and self.password:
                smtp.login(self.username, self.password)
            smtp.send_message(message)


_console = ConsoleMailer()


def get_mailer(settings: Settings) -> Mailer:
    if settings.mail_backend == "console":
        return _console
    return SmtpMailer(
        host=settings.smtp_host,
        port=settings.smtp_port,
        sender=settings.mail_from,
        username=settings.smtp_username,
        password=settings.smtp_password.get_secret_value() if settings.smtp_password else None,
        starttls=settings.smtp_starttls,
        implicit_tls=settings.smtp_implicit_tls,
    )


def verification_email(to: str, link: str) -> Email:
    return Email(
        to=to,
        subject="Confirm your email address for Almanac",
        text=(
            "Confirm your email address to finish setting up your Almanac account:\n\n"
            f"{link}\n\nThe link expires in 24 hours. "
            "If you did not create an account, ignore this message.\n"
        ),
    )


def password_reset_email(to: str, link: str) -> Email:
    return Email(
        to=to,
        subject="Reset your Almanac password",
        text=(
            "Someone asked to reset the password of your Almanac account. "
            "To choose a new password, open:\n\n"
            f"{link}\n\nThe link expires in 30 minutes and works once. "
            "If it was not you, ignore this message; your password has not changed.\n"
        ),
    )


def invitation_email(to: str, link: str, *, org_name: str, inviter: str, role: str) -> Email:
    return Email(
        to=to,
        subject=f"{inviter} invited you to {org_name} on Almanac",
        text=(
            f"{inviter} invited you to join {org_name} on Almanac as {role}.\n\n"
            f"Accept the invitation:\n{link}\n\nThe invitation expires in 7 days.\n"
        ),
    )


def run_finished_email(to: str, link: str, *, org_name: str, succeeded: bool) -> Email:
    outcome = "is ready" if succeeded else "failed"
    return Email(
        to=to,
        subject=f"Your Almanac forecast for {org_name} {outcome}",
        text=f"The forecast run you started for {org_name} {outcome}.\n\nOpen it: {link}\n",
    )
