"""Fixed-window rate limiting backed by PostgreSQL, so limits hold across API replicas."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

_INCREMENT = text(
    """
    INSERT INTO rate_limit_counters (bucket, window_start, count) VALUES (:bucket, :window_start, 1)
    ON CONFLICT (bucket, window_start) DO UPDATE SET count = rate_limit_counters.count + 1
    RETURNING count
    """
)


@dataclass(frozen=True, slots=True)
class Limit:
    name: str
    max_hits: int
    window: timedelta


LOGIN_PER_ACCOUNT = Limit("login-account", 10, timedelta(minutes=15))
LOGIN_PER_IP = Limit("login-ip", 50, timedelta(minutes=15))
MFA_PER_SESSION = Limit("mfa-session", 5, timedelta(minutes=15))
# Every check of a second factor (sign-in and signed-in step-up) counts against the user, whichever session
# it comes from, so opening new sessions does not buy more guesses.
MFA_PER_USER = Limit("mfa-user", 10, timedelta(minutes=15))
# Email verification asks for the account's password; cap guesses per link.
VERIFY_PER_TOKEN = Limit("verify-token", 5, timedelta(minutes=15))
SIGNUP_PER_IP = Limit("signup-ip", 10, timedelta(hours=1))
EMAIL_PER_ADDRESS = Limit("email-address", 5, timedelta(hours=1))
EMAIL_PER_IP = Limit("email-ip", 20, timedelta(hours=1))
API_KEY_REQUESTS = Limit("api-key", 600, timedelta(minutes=1))
UPLOADS_PER_ORG = Limit("uploads-org", 60, timedelta(hours=1))


class RateLimited(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__("rate limit exceeded")
        self.retry_after = retry_after


def hit(session: Session, limit: Limit, key: str, *, now: datetime | None = None) -> None:
    """Count one hit for ``key`` under ``limit``; raise :class:`RateLimited` once the window is full.

    The counter is written in its own short transaction on a separate connection, so it survives the
    rollback of a request that fails afterwards (for example, a failed login).
    """
    now = now or datetime.now(UTC)
    seconds = int(limit.window.total_seconds())
    window_start = datetime.fromtimestamp(int(now.timestamp()) // seconds * seconds, tz=UTC)
    bucket = f"{limit.name}:{key}"[:200]
    engine = session.get_bind().engine
    with engine.connect() as connection:
        count = connection.execute(_INCREMENT, {"bucket": bucket, "window_start": window_start}).scalar_one()
        connection.commit()
    if count > limit.max_hits:
        retry_after = int((window_start + limit.window - now).total_seconds()) + 1
        raise RateLimited(retry_after=max(retry_after, 1))
