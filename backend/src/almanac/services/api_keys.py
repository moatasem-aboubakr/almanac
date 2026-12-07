"""Organization API keys: ``alm_<prefix>_<secret>``, shown once, stored as a SHA-256 hash."""

from __future__ import annotations

import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from almanac.db.models import ApiKey
from almanac.db.session import get_context, set_context
from almanac.errors import InvalidInput, NotFound
from almanac.security import crypto
from almanac.services import audit
from almanac.services.access import OrgAccess, Permission, check_limit, lock_org, usage

_FORMAT = re.compile(r"^alm_([a-z2-7]{10})_([A-Za-z0-9_-]{43})$")
_TOUCH_INTERVAL = timedelta(minutes=5)


@dataclass(frozen=True, slots=True)
class CreatedKey:
    key: ApiKey
    secret: str


def create(
    db: Session, access: OrgAccess, *, name: str, scope: str, expires_in_days: int | None
) -> CreatedKey:
    access.require(Permission.MANAGE_API_KEYS)
    name = name.strip()
    if not 1 <= len(name) <= 60:
        raise InvalidInput("Use 1 to 60 characters for the name.", details={"field": "name"})
    if scope not in ("read", "write"):
        raise InvalidInput("Scope must be read or write.", details={"field": "scope"})
    if expires_in_days is not None and not 1 <= expires_in_days <= 730:
        raise InvalidInput("Expiry must be 1 to 730 days.", details={"field": "expires_in_days"})
    lock_org(db, access.org.id)
    check_limit(
        access, usage(db, access.org.id)["api_keys"], 1, limit=access.limits.max_api_keys, what="API keys"
    )
    prefix = "".join(secrets.choice("abcdefghijklmnopqrstuvwxyz234567") for _ in range(10))
    secret = f"alm_{prefix}_{secrets.token_urlsafe(32)}"
    key = ApiKey(
        org_id=access.org.id,
        name=name,
        prefix=prefix,
        key_hash=crypto.token_hash(secret),
        scope=scope,
        created_by=access.user.id if access.user else None,
        expires_at=datetime.now(UTC) + timedelta(days=expires_in_days) if expires_in_days else None,
    )
    db.add(key)
    db.flush()
    audit.record(
        db,
        access.actor,
        "api_key.created",
        org_id=access.org.id,
        target_type="api_key",
        target_id=key.id,
        details={"name": name, "scope": scope, "prefix": prefix},
    )
    return CreatedKey(key=key, secret=secret)


def list_keys(db: Session, access: OrgAccess) -> list[ApiKey]:
    access.require(Permission.MANAGE_API_KEYS)
    return list(
        db.scalars(select(ApiKey).where(ApiKey.org_id == access.org.id).order_by(ApiKey.created_at.desc()))
    )


def revoke(db: Session, access: OrgAccess, key_id: uuid.UUID) -> None:
    access.require(Permission.MANAGE_API_KEYS)
    key = db.get(ApiKey, key_id)
    if key is None or key.org_id != access.org.id or key.revoked_at is not None:
        raise NotFound("API key not found.")
    key.revoked_at = datetime.now(UTC)
    audit.record(
        db, access.actor, "api_key.revoked", org_id=access.org.id, target_type="api_key", target_id=key_id
    )


def authenticate(db: Session, presented: str) -> ApiKey | None:
    """Return the live key for a presented secret, or None. Malformed input never reaches the database."""
    if not _FORMAT.match(presented):
        return None
    key_hash = crypto.token_hash(presented)
    set_context(db, get_context(db).with_api_key(key_hash.hex()))
    key = db.scalar(select(ApiKey).where(ApiKey.key_hash == key_hash))
    now = datetime.now(UTC)
    if key is None or key.revoked_at is not None or (key.expires_at is not None and key.expires_at <= now):
        return None
    set_context(db, get_context(db).with_org(key.org_id))
    if key.last_used_at is None or now - key.last_used_at >= _TOUCH_INTERVAL:
        key.last_used_at = now
    return key
