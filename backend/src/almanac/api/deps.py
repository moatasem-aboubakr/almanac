"""Request-scoped dependencies: database session, caller identity, CSRF and organization access."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy.orm import Session

from almanac.config import Settings, get_settings
from almanac.db.models import ApiKey, User
from almanac.db.models import Session as SessionRow
from almanac.db.session import DbContext, get_sessionmaker, set_context
from almanac.errors import MfaRequired, PermissionDenied, Unauthenticated
from almanac.security import crypto, ratelimit
from almanac.services import accounts, api_keys
from almanac.services.access import OrgAccess, resolve

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def cookie_names(settings: Settings) -> tuple[str, str]:
    """Session and CSRF cookie names. The __Host- prefix (HTTPS only) pins cookies to this exact host."""
    if settings.cookie_secure:
        return "__Host-almanac_session", "__Host-almanac_csrf"
    return "almanac_session", "almanac_csrf"


def get_db() -> Iterator[Session]:
    """One session per request. Routes commit explicitly; anything uncommitted is rolled back."""
    session = get_sessionmaker()()
    set_context(session, DbContext())
    try:
        yield session
    finally:
        if session.in_transaction():
            session.rollback()
        session.close()


SettingsDep = Annotated[Settings, Depends(get_settings)]
DbDep = Annotated[Session, Depends(get_db)]


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@dataclass(frozen=True, slots=True)
class Principal:
    """The authenticated caller: a user with a browser session, or an API key."""

    user: User | None = None
    session: SessionRow | None = None
    session_token: str | None = None
    api_key: ApiKey | None = None


def _authenticate(request: Request, db: Session, settings: Settings) -> Principal | None:
    authorization = request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        presented = authorization[7:].strip()
        key = api_keys.authenticate(db, presented)
        if key is None:
            raise Unauthenticated("The API key is invalid, expired or revoked.")
        ratelimit.hit(db, ratelimit.API_KEY_REQUESTS, key.prefix)
        _persist_touch(db)
        return Principal(api_key=key)
    token = request.cookies.get(cookie_names(settings)[0])
    if not token:
        return None
    found = accounts.authenticate_session(db, settings, token)
    if found is None:
        db.commit()  # persist the deletion of an expired session
        return None
    row, user = found
    _persist_touch(db)
    set_context(db, DbContext(user_id=user.id))
    return Principal(user=user, session=row, session_token=token)


def _persist_touch(db: Session) -> None:
    """Commit a changed last-seen or last-used time now, so read-only requests also keep a session alive.
    The session's context is re-applied to the next transaction, so committing here is safe."""
    if db.dirty:
        db.commit()


def _check_csrf(request: Request, settings: Settings, principal: Principal, presented: str | None) -> None:
    if request.method not in UNSAFE_METHODS or principal.session_token is None:
        return
    if not presented or not crypto.csrf_valid(
        settings.secret_key.get_secret_value().encode(), principal.session_token, presented
    ):
        raise PermissionDenied("Missing or invalid CSRF token. Reload the page and try again.")


def optional_principal(request: Request, db: DbDep, settings: SettingsDep) -> Principal | None:
    principal = _authenticate(request, db, settings)
    if principal is not None and principal.session is not None and principal.session.mfa_pending:
        return None
    return principal


def mfa_pending_principal(
    request: Request,
    db: DbDep,
    settings: SettingsDep,
    x_csrf_token: Annotated[str | None, Header()] = None,
) -> Principal:
    """A browser session that passed the password step and is waiting for its second factor."""
    principal = _authenticate(request, db, settings)
    if principal is None or principal.session is None or not principal.session.mfa_pending:
        raise Unauthenticated("Sign in first.")
    _check_csrf(request, settings, principal, x_csrf_token)
    return principal


def user_principal(
    request: Request,
    db: DbDep,
    settings: SettingsDep,
    x_csrf_token: Annotated[str | None, Header()] = None,
) -> Principal:
    """A fully signed-in user with a browser session. API keys are refused: account actions need a person."""
    principal = _authenticate(request, db, settings)
    if principal is None or principal.api_key is not None:
        raise Unauthenticated("Sign in to continue.")
    assert principal.session is not None
    if principal.session.mfa_pending:
        raise MfaRequired("Enter the code from your authenticator app to finish signing in.")
    _check_csrf(request, settings, principal, x_csrf_token)
    return principal


def any_principal(
    request: Request,
    db: DbDep,
    settings: SettingsDep,
    x_csrf_token: Annotated[str | None, Header()] = None,
) -> Principal:
    """A signed-in user or an API key."""
    principal = _authenticate(request, db, settings)
    if principal is None:
        raise Unauthenticated("Sign in or provide an API key.")
    if principal.session is not None and principal.session.mfa_pending:
        raise MfaRequired("Enter the code from your authenticator app to finish signing in.")
    _check_csrf(request, settings, principal, x_csrf_token)
    return principal


UserDep = Annotated[Principal, Depends(user_principal)]
AnyPrincipalDep = Annotated[Principal, Depends(any_principal)]


def org_access(slug: str, request: Request, db: DbDep, principal: AnyPrincipalDep) -> OrgAccess:
    if principal.user is not None:
        set_context(db, DbContext(user_id=principal.user.id))
    access = resolve(db, slug, user=principal.user, api_key=principal.api_key, ip_address=client_ip(request))
    request.state.org_id = str(access.org.id)
    return access


OrgDep = Annotated[OrgAccess, Depends(org_access)]
