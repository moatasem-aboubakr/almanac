"""Password hashing, opaque tokens, secret encryption and CSRF tokens."""

from __future__ import annotations

import hashlib
import hmac
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

# OWASP Password Storage Cheat Sheet (2025): argon2id, m=19 MiB, t=2, p=1 as the minimum configuration.
_hasher = PasswordHasher(time_cost=2, memory_cost=19 * 1024, parallelism=1, hash_len=32, salt_len=16)
# Verifying against this hash when an account does not exist keeps response times uniform.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(32))

PASSWORD_MIN_LENGTH = 12
PASSWORD_MAX_LENGTH = 128


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    """Constant-work check; pass ``None`` for unknown accounts to spend the same time."""
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


def password_problem(password: str, *, email: str) -> str | None:
    """Return why a new password is unacceptable, or None. Length rules follow NIST SP 800-63B."""
    if len(password) < PASSWORD_MIN_LENGTH:
        return f"Use at least {PASSWORD_MIN_LENGTH} characters."
    if len(password) > PASSWORD_MAX_LENGTH:
        return f"Use at most {PASSWORD_MAX_LENGTH} characters."
    if len(set(password)) < 4:
        return "Use a less repetitive password."
    local_part = email.split("@", 1)[0].lower()
    if len(local_part) >= 4 and local_part in password.lower():
        return "Do not include your email address in the password."
    return None


def new_token(nbytes: int = 32) -> str:
    """A URL-safe random token with ``nbytes`` of entropy."""
    return secrets.token_urlsafe(nbytes)


def token_hash(token: str) -> bytes:
    """SHA-256 of a high-entropy token. Fast hashing is correct here: tokens are not guessable."""
    return hashlib.sha256(token.encode()).digest()


def recovery_code_hash(secret: bytes, *, user_id: bytes, code: str) -> bytes:
    """HMAC-SHA256 of a normalized recovery code under the server secret, bound to its user. Recovery codes
    are short enough to enumerate, so a database copy alone must not be enough to check guesses."""
    return hmac.new(secret, b"recovery:" + user_id + b":" + code.encode(), hashlib.sha256).digest()


def encrypt(key: bytes, plaintext: bytes, *, associated_data: bytes) -> bytes:
    nonce = secrets.token_bytes(12)
    return nonce + AESGCM(key).encrypt(nonce, plaintext, associated_data)


def decrypt(key: bytes, blob: bytes, *, associated_data: bytes) -> bytes:
    return AESGCM(key).decrypt(blob[:12], blob[12:], associated_data)


def csrf_token(secret: bytes, session_token: str) -> str:
    """CSRF token bound to the session: HMAC of the session token, so it cannot be reused across sessions."""
    return hmac.new(secret, b"csrf:" + session_token.encode(), hashlib.sha256).hexdigest()


def csrf_valid(secret: bytes, session_token: str, presented: str) -> bool:
    return hmac.compare_digest(csrf_token(secret, session_token), presented)
