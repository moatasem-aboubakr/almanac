"""Database engine, sessions and the tenant context that row-level security reads.

Every transaction starts by setting ``app.org_id``, ``app.user_id``, ``app.api_key_hash`` and
``app.invite_token_hash`` with ``set_config(..., is_local => true)``. The values live only for that
transaction, so a pooled connection can never carry one tenant's context into another request.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import lru_cache

from sqlalchemy import Connection, Engine, create_engine, event, text
from sqlalchemy.orm import Session, SessionTransaction, sessionmaker

from almanac.config import get_settings

_CONTEXT_KEY = "almanac.db_context"
_TIMEOUT_KEY = "almanac.statement_timeout_ms"
_SET_CONTEXT = text(
    "SELECT set_config('app.org_id', :org_id, true), set_config('app.user_id', :user_id, true), "
    "set_config('app.api_key_hash', :api_key_hash, true), "
    "set_config('app.invite_token_hash', :invite_token_hash, true)"
)
_SET_TIMEOUT = text("SELECT set_config('statement_timeout', :ms, true)")


@dataclass(frozen=True, slots=True)
class DbContext:
    """Who a transaction acts for. Empty fields are sent as empty strings, which policies treat as NULL."""

    org_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None
    api_key_hash: str | None = None
    invite_token_hash: str | None = None

    def with_org(self, org_id: uuid.UUID) -> DbContext:
        return replace(self, org_id=org_id)

    def with_invite_token(self, token_hash_hex: str) -> DbContext:
        return replace(self, invite_token_hash=token_hash_hex)

    def with_api_key(self, key_hash_hex: str) -> DbContext:
        return replace(self, api_key_hash=key_hash_hex)


def build_engine(url: str, *, pool_size: int = 10, statement_timeout_ms: int = 15_000) -> Engine:
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=pool_size,
        max_overflow=pool_size,
        pool_recycle=1800,
        connect_args={"options": f"-c statement_timeout={statement_timeout_ms}", "connect_timeout": 5},
    )


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    settings = get_settings()
    return build_engine(
        settings.database_url,
        pool_size=settings.database_pool_size,
        statement_timeout_ms=settings.database_statement_timeout_ms,
    )


@lru_cache(maxsize=1)
def get_sessionmaker() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False, autoflush=True)


def set_context(session: Session, context: DbContext) -> None:
    """Set the context for the session's next transactions and apply it to an open one."""
    session.info[_CONTEXT_KEY] = context
    if session.in_transaction():
        session.execute(_SET_CONTEXT, _context_params(context))


def get_context(session: Session) -> DbContext:
    context = session.info.get(_CONTEXT_KEY)
    return context if isinstance(context, DbContext) else DbContext()


@contextmanager
def session_scope(
    context: DbContext | None = None, *, statement_timeout_ms: int | None = None
) -> Iterator[Session]:
    """A session that commits on success and rolls back on any exception.

    ``statement_timeout_ms`` replaces the connection's statement timeout (the API's short default) for
    this session's transactions only; the worker passes its own, longer limit for whole-organization reads
    and writes.
    """
    session = get_sessionmaker()()
    if statement_timeout_ms is not None:
        session.info[_TIMEOUT_KEY] = int(statement_timeout_ms)
    set_context(session, context or DbContext())
    try:
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


def _context_params(context: DbContext) -> dict[str, str]:
    return {
        "org_id": str(context.org_id) if context.org_id else "",
        "user_id": str(context.user_id) if context.user_id else "",
        "api_key_hash": context.api_key_hash or "",
        "invite_token_hash": context.invite_token_hash or "",
    }


@event.listens_for(Session, "after_begin")
def _apply_context(session: Session, transaction: SessionTransaction, connection: Connection) -> None:
    connection.execute(_SET_CONTEXT, _context_params(get_context(session)))
    timeout = session.info.get(_TIMEOUT_KEY)
    if isinstance(timeout, int):
        connection.execute(_SET_TIMEOUT, {"ms": str(timeout)})
