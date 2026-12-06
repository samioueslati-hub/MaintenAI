"""Verified tenant sessions.

The API layer (next phase) must obtain ``user_id`` from a verified JWT and may take the
*requested* ``company_id`` from the client (header/path). The requested company is never
trusted: :func:`tenant_session` asks PostgreSQL to verify that the user is active, the
company is active and the membership is active, loads the membership's role and
permissions, and raises :class:`TenantAccessDenied` otherwise. The same verification is
embedded in every RLS policy, so a bug that skips this function still sees no data.

Usage::

    with tenant_session(user_id, requested_company_id, require="work_order.create") as db:
        ctx = current_tenant(db)
        db.add(WorkOrder(...))   # company_id is stamped from ctx
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.session import (
    AUTH_INFO_KEY,
    TENANT_INFO_KEY,
    AuthIdentity,
    MaintenAISession,
    get_sessionmaker,
)


class TenantAccessDenied(PermissionError):
    """The user may not act in the requested company. Deliberately vague: it does not
    reveal whether the company exists."""

    def __init__(self) -> None:
        super().__init__("access to the requested company is not permitted")


class PermissionDenied(PermissionError):
    def __init__(self, permission: str) -> None:
        super().__init__(f"missing permission: {permission}")
        self.permission = permission


@dataclass(frozen=True, slots=True)
class TenantContext:
    user_id: uuid.UUID
    company_id: uuid.UUID
    membership_id: uuid.UUID
    role_id: uuid.UUID
    role_name: str
    permissions: frozenset[str]

    def has(self, permission: str) -> bool:
        return permission in self.permissions

    def require(self, *permissions: str) -> None:
        for permission in permissions:
            if permission not in self.permissions:
                raise PermissionDenied(permission)


SessionFactory = Callable[[], MaintenAISession]

_RESOLVE_MEMBERSHIP_SQL = text(
    """
    SELECT m.id AS membership_id, m.role_id, r.name AS role_name
    FROM company_memberships m
    JOIN roles r ON r.company_id = m.company_id AND r.id = m.role_id
    WHERE m.id = app.current_membership_id()
    """
)
_LOAD_PERMISSIONS_SQL = text(
    """
    SELECT p.code
    FROM role_permissions rp
    JOIN permissions p ON p.id = rp.permission_id
    WHERE rp.role_id = :role_id
    """
)


@contextmanager
def _transaction(session: Session) -> Iterator[None]:
    """Commit on success, roll back on error. Unlike ``session.begin()`` this tolerates an
    inner ``session.commit()``: the session autobegins a new transaction, the
    ``after_begin`` hook re-applies the tenant context, and we commit that one at the end."""
    session.begin()
    try:
        yield
    except BaseException:
        session.rollback()
        raise
    else:
        session.commit()


def _as_uuid(value: uuid.UUID | str) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise TenantAccessDenied() from exc


def _resolve_context(session: Session, user_id: uuid.UUID, company_id: uuid.UUID) -> TenantContext:
    row = session.execute(_RESOLVE_MEMBERSHIP_SQL).one_or_none()
    if row is None:
        raise TenantAccessDenied()
    permissions = frozenset(
        session.execute(_LOAD_PERMISSIONS_SQL, {"role_id": row.role_id}).scalars()
    )
    return TenantContext(
        user_id=user_id,
        company_id=company_id,
        membership_id=row.membership_id,
        role_id=row.role_id,
        role_name=row.role_name,
        permissions=permissions,
    )


@contextmanager
def tenant_session(
    user_id: uuid.UUID | str,
    company_id: uuid.UUID | str,
    *,
    require: str | tuple[str, ...] | None = None,
    session_factory: SessionFactory | None = None,
    before_resolve: Callable[[Session], None] | None = None,
) -> Iterator[MaintenAISession]:
    """One transaction acting as ``user_id`` inside ``company_id``. Commits on success,
    rolls back on any exception. Raises TenantAccessDenied / PermissionDenied before
    yielding if the membership or permission check fails.

    ``before_resolve`` runs first, inside the same transaction (the API uses it to reject
    a revoked login session with 401 before the company is even considered)."""
    uid, cid = _as_uuid(user_id), _as_uuid(company_id)
    factory = session_factory or get_sessionmaker()
    session = factory()
    session.info[AUTH_INFO_KEY] = AuthIdentity(user_id=uid, company_id=cid)
    try:
        with _transaction(session):
            if before_resolve is not None:
                before_resolve(session)
            ctx = _resolve_context(session, uid, cid)
            session.info[TENANT_INFO_KEY] = ctx
            if require:
                ctx.require(*((require,) if isinstance(require, str) else require))
            yield session
    finally:
        session.info.pop(TENANT_INFO_KEY, None)
        session.info.pop(AUTH_INFO_KEY, None)
        session.close()


@contextmanager
def user_session(
    user_id: uuid.UUID | str, *, session_factory: SessionFactory | None = None
) -> Iterator[MaintenAISession]:
    """Authenticated but not yet inside a company: the user can read their own profile
    and their own memberships (company picker), create a company, accept an invitation.
    No tenant data is visible."""
    uid = _as_uuid(user_id)
    factory = session_factory or get_sessionmaker()
    session = factory()
    session.info[AUTH_INFO_KEY] = AuthIdentity(user_id=uid)
    try:
        with _transaction(session):
            yield session
    finally:
        session.info.pop(AUTH_INFO_KEY, None)
        session.close()


@contextmanager
def anonymous_session(
    *, session_factory: SessionFactory | None = None
) -> Iterator[MaintenAISession]:
    """No identity at all: only the registration/login SECURITY DEFINER functions and
    global reference tables are usable."""
    factory = session_factory or get_sessionmaker()
    session = factory()
    try:
        with _transaction(session):
            yield session
    finally:
        session.close()


def current_tenant(session: Session) -> TenantContext:
    ctx = session.info.get(TENANT_INFO_KEY)
    if ctx is None:
        raise TenantAccessDenied()
    return ctx
