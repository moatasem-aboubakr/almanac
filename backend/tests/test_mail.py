"""SMTP delivery: TLS must authenticate the relay before credentials or messages are sent."""

from __future__ import annotations

import base64
import contextlib
import datetime as dt
import os
import secrets
import smtplib
import socket
import ssl
import threading
from pathlib import Path
from typing import Any, ClassVar

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from almanac import mail
from almanac.config import Settings
from almanac.mail import Email, SmtpMailer


@pytest.fixture(autouse=True)
def _no_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the settings a test passes count (the API tests set ALMANAC_MAIL_BACKEND=console)."""
    for name in list(os.environ):
        if name.startswith("ALMANAC_"):
            monkeypatch.delenv(name)


RESET = Email(to="victim@example.com", subject="Reset", text="https://x/reset-password?token=SECRET")


class FakeSmtp:
    """Records how smtplib is driven."""

    instances: ClassVar[list[FakeSmtp]] = []

    def __init__(self, host: str, port: int, **kwargs: Any) -> None:
        self.host, self.port, self.kwargs = host, port, kwargs
        self.calls: list[tuple[str, Any]] = []
        FakeSmtp.instances.append(self)

    def __enter__(self) -> FakeSmtp:
        return self

    def __exit__(self, *exc: object) -> None:
        self.calls.append(("quit", None))

    def starttls(self, *, context: ssl.SSLContext | None = None) -> None:
        self.calls.append(("starttls", context))

    def login(self, username: str, password: str) -> None:
        self.calls.append(("login", username))

    def send_message(self, message: Any) -> None:
        self.calls.append(("send", message["To"]))


@pytest.fixture
def fake_smtp(monkeypatch: pytest.MonkeyPatch) -> type[FakeSmtp]:
    FakeSmtp.instances = []
    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSmtp)
    return FakeSmtp


def mailer(**overrides: Any) -> SmtpMailer:
    values: dict[str, Any] = {
        "host": "smtp.example.com",
        "port": 587,
        "sender": "Almanac <no-reply@almanac.example.com>",
        "username": "smtp-user",
        "password": "smtp-secret-password",
        "starttls": True,
    }
    values.update(overrides)
    return SmtpMailer(**values)


def assert_verifying(context: object) -> None:
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True


def test_starttls_verifies_the_certificate_and_host_name(fake_smtp: type[FakeSmtp]) -> None:
    mailer().send(RESET)
    (smtp,) = fake_smtp.instances
    assert [name for name, _ in smtp.calls] == ["starttls", "login", "send", "quit"]
    assert_verifying(smtp.calls[0][1])


def test_implicit_tls_connects_with_a_verifying_context(fake_smtp: type[FakeSmtp]) -> None:
    mailer(port=465, starttls=False, implicit_tls=True).send(RESET)
    (smtp,) = fake_smtp.instances
    assert_verifying(smtp.kwargs["context"])
    assert [name for name, _ in smtp.calls] == ["login", "send", "quit"]


def test_get_mailer_passes_the_tls_settings() -> None:
    settings = Settings(
        _env_file=None,
        environment="development",
        database_url="postgresql+psycopg://u:p@db/x",
        secret_key=secrets.token_hex(32),
        encryption_key=base64.b64encode(secrets.token_bytes(32)).decode(),
        smtp_port=465,
        smtp_implicit_tls=True,
    )
    built = mail.get_mailer(settings)
    assert isinstance(built, SmtpMailer)
    assert (built.implicit_tls, built.starttls) == (True, False)


# --- against a relay with a self-signed certificate ------------------------------------------------


def _self_signed(folder: Path) -> ssl.SSLContext:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "attacker.invalid")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    cert_path, key_path = folder / "cert.pem", folder / "key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_path, key_path)
    return context


def _relay(listener: socket.socket, context: ssl.SSLContext, received: list[str]) -> None:
    """A relay that offers STARTTLS with its own certificate and records everything sent after it."""
    connection, _ = listener.accept()
    with connection, contextlib.suppress(OSError):
        plain = connection.makefile("rwb")
        for line in ("220 relay ESMTP", None, "250-relay\r\n250 STARTTLS", None, "220 go ahead"):
            if line is None:
                plain.readline()
            else:
                plain.write(line.encode() + b"\r\n")
                plain.flush()
        tls = context.wrap_socket(connection, server_side=True)
        secure = tls.makefile("rwb")
        while raw := secure.readline():
            line = raw.decode(errors="replace").rstrip("\r\n")
            received.append(line)
            verb = line.split(" ", 1)[0].upper()
            reply = {"EHLO": "250-relay\r\n250 AUTH PLAIN", "AUTH": "235 ok", "QUIT": "221 bye"}.get(
                verb, "250 ok"
            )
            secure.write(reply.encode() + b"\r\n")
            secure.flush()
            if verb == "QUIT":
                break


def test_a_relay_with_an_untrusted_certificate_gets_neither_credentials_nor_mail(tmp_path: Path) -> None:
    context = _self_signed(tmp_path)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        received: list[str] = []
        relay = threading.Thread(target=_relay, args=(listener, context, received), daemon=True)
        relay.start()
        with pytest.raises(ssl.SSLCertVerificationError):
            mailer(host="127.0.0.1", port=listener.getsockname()[1]).send(RESET)
        relay.join(5)
    assert received == []
