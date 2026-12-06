"""Request dependencies: identity, database sessions, permissions, CSRF/origin checks.

Identity comes only from a verified access token. The company comes from the URL path and
is *requested*, never trusted: :func:`get_tenant_db` hands it to ``tenant_session``, which
asks PostgreSQL to verify the membership; RLS re-verifies it in every policy.

Database dependencies use ``scope="function"`` so the transaction commits (or rolls back)
*before* the response is sent - a commit failure becomes an error response, never a
success response for data that was not stored.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Path, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import CsrfRejected, InvalidSession, NotAuthenticated
from app.core.security import InvalidTokenError, decode_access_token
from app.db.session import get_sessionmaker
from app.db.tenant import SessionFactory, TenantContext, current_tenant, tenant_session, user_session
from app.repositories import auth_sessions

CSRF_HEADER = "X-CSRF-Token"
ROLLBACK_CLEANUPS_KEY = "maintenai.rollback_cleanups"

_bearer = HTTPBearer(auto_error=False, scheme_name="AccessToken",
                     description="Short-lived JWT access token from /auth/login or /auth/refresh.")


def get_session_factory() -> SessionFactory:
    """Overridable in tests (e.g. to inject commit failures)."""
    return get_sessionmaker()


SessionFactoryDep = Annotated[SessionFactory, Depends(get_session_factory)]


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: uuid.UUID
    session_id: uuid.UUID


def get_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    """Verifies the token signature and claims only. Endpoints touching data also check
    that the login session is still active (see get_user_db / get_tenant_db)."""
    if credentials is None:
        raise NotAuthenticated()
    try:
        claims = decode_access_token(credentials.credentials)
    except InvalidTokenError:
        raise InvalidSession() from None
    return Principal(claims.user_id, claims.session_id)


def get_optional_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal | None:
    if credentials is None:
        return None
    try:
        claims = decode_access_token(credentials.credentials)
    except InvalidTokenError:
        return None
    return Principal(claims.user_id, claims.session_id)


PrincipalDep = Annotated[Principal, Depends(get_principal)]


def _require_active_session(principal: Principal) -> Callable[[Session], None]:
    def check(db: Session) -> None:
        # Revocation (logout, password change, reuse detection) takes effect immediately,
        # not when the access token expires.
        if not auth_sessions.is_active(db, principal.session_id):
            raise InvalidSession()

    return check


def get_user_db(principal: PrincipalDep, session_factory: SessionFactoryDep) -> Iterator[Session]:
    """User-level transaction (no company): own profile, own memberships, create company."""
    with user_session(principal.user_id, session_factory=session_factory) as db:
        _require_active_session(principal)(db)
        yield db


def get_tenant_db(
    company_id: Annotated[uuid.UUID, Path(description="Company to act in; membership is verified.")],
    principal: PrincipalDep,
    session_factory: SessionFactoryDep,
) -> Iterator[Session]:
    """Verified tenant transaction. 401 if the login session is revoked, 403
    ``company_access_denied`` if the user is not an active member of an active company
    (indistinguishable from a company that does not exist)."""
    cleanups: list[Callable[[], None]] = []
    try:
        with tenant_session(principal.user_id, company_id, session_factory=session_factory,
                            before_resolve=_require_active_session(principal)) as db:
            db.info[ROLLBACK_CLEANUPS_KEY] = cleanups
            yield db
    except BaseException:
        # The transaction rolled back (request error or failed COMMIT): undo side effects
        # outside the database, e.g. delete a file that was already written to storage.
        for cleanup in cleanups:
            try:
                cleanup()
            except Exception:  # noqa: BLE001 - never mask the original error
                logging.getLogger("maintenai.api").exception("rollback cleanup failed")
        raise


def on_rollback(db: Session, cleanup: Callable[[], None]) -> None:
    """Run ``cleanup`` if this request's tenant transaction does not commit."""
    db.info[ROLLBACK_CLEANUPS_KEY].append(cleanup)


UserDb = Annotated[Session, Depends(get_user_db, scope="function")]
TenantDb = Annotated[Session, Depends(get_tenant_db, scope="function")]


def get_tenant_context(db: TenantDb) -> TenantContext:
    return current_tenant(db)


TenantContextDep = Annotated[TenantContext, Depends(get_tenant_context)]


def get_client_inet(request: Request) -> str | None:
    """Client IP for audit records (None when unknown)."""
    from app.core.client_ip import client_ip

    ip = client_ip(request)
    return None if ip == "0.0.0.0" else ip


ClientInet = Annotated[str | None, Depends(get_client_inet)]


def require_permission(*codes: str) -> Callable[[TenantContext], TenantContext]:
    """``Depends(require_permission("work_order.create"))`` -> 403 permission_denied."""

    def dependency(ctx: TenantContextDep) -> TenantContext:
        ctx.require(*codes)
        return ctx

    dependency.__name__ = f"require_{'_'.join(c.replace('.', '_') for c in codes)}"
    return dependency


# ------------------------------------------------------------------------ CSRF / origin


def verify_origin(request: Request) -> None:
    """Rejects cross-site browser requests to cookie-sensitive endpoints.

    * ``Sec-Fetch-Site`` (sent by all current browsers) must be same-origin, same-site
      or none (user-initiated).
    * ``Origin``, when present, must be an allowed CORS origin or the API's own origin.
    Non-browser clients send neither header and pass; they cannot carry a victim's
    cookies anyway. The refresh/logout endpoints additionally require the CSRF token."""
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site is not None and fetch_site not in {"same-origin", "same-site", "none"}:
        raise CsrfRejected()
    origin = request.headers.get("origin")
    if origin is not None:
        own = f"{request.url.scheme}://{request.url.netloc}"
        if origin != own and origin not in get_settings().cors_origins:
            raise CsrfRejected()


OriginChecked = Depends(verify_origin)
