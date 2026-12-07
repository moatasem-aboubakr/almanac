"""Append-only audit log of security-relevant and data-changing actions."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from almanac.db.models import AuditEvent


@dataclass(frozen=True, slots=True)
class Actor:
    """Who performed an action: a user, an API key, or the system (both None)."""

    user_id: uuid.UUID | None = None
    api_key_id: uuid.UUID | None = None
    ip_address: str | None = None


SYSTEM = Actor()


def record(
    db: Session,
    actor: Actor,
    action: str,
    *,
    org_id: uuid.UUID | None = None,
    target_type: str | None = None,
    target_id: object | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Add an audit event to the current transaction; it commits or rolls back with the action itself."""
    db.add(
        AuditEvent(
            org_id=org_id,
            actor_user_id=actor.user_id,
            actor_api_key_id=actor.api_key_id,
            action=action,
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            ip_address=actor.ip_address,
            details=details or {},
        )
    )
