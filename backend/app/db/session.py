"""Engine, session factory and the safety hooks that bind tenant context to transactions.

Tenant context lives in two PostgreSQL custom settings:

* ``app.current_user_id``    - the authenticated user (from a verified JWT, never the client)
* ``app.current_company_id`` - the company the user *asked* to act in

They are always written with ``set_config(..., is_local => true)``, i.e. ``SET LOCAL``:
PostgreSQL discards them at COMMIT/ROLLBACK, so a pooled connection cannot carry them
into another request. The database then *verifies* the pair: ``app.current_company_id()``
returns NULL unless the user has an active membership in an active company, and every RLS
policy compares against that verified value.

Defence in depth:
1. ``after_begin`` re-applies the context at the start of *every* transaction of a
   context-bearing session, so an inner ``commit()`` cannot drop the user into an
   unscoped transaction (and an unscoped transaction sees zero tenant rows anyway).
2. A pool ``checkin`` hook clears both settings at session level before a connection is
   returned to the pool, in case anything ever used a non-local ``SET``.
3. ``before_flush`` fills ``company_id`` of new tenant rows from the verified context and
   refuses rows that name a different company.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from functools import lru_cache

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

logger = logging.getLogger(__name__)

AUTH_INFO_KEY = "maintenai.auth"
TENANT_INFO_KEY = "maintenai.tenant"

_APPLY_CONTEXT_SQL = text(
    "SELECT set_config('app.current_user_id', :user_id, true), "
    "set_config('app.current_company_id', :company_id, true)"
)
_CLEAR_CONTEXT_SQL = (
    "SELECT set_config('app.current_user_id', '', false), "
    "set_config('app.current_company_id', '', false)"
)


class CrossTenantWriteError(PermissionError):
    """A new row names a company other than the verified tenant context."""


@dataclass(frozen=True, slots=True)
class AuthIdentity:
    """What the session asserts to PostgreSQL. ``company_id`` is a *request*; it becomes
    trusted only after app.current_company_id() verifies the membership."""

    user_id: uuid.UUID
    company_id: uuid.UUID | None = None


class MaintenAISession(Session):
    """Session subclass so our event hooks never affect unrelated Session instances."""


@event.listens_for(MaintenAISession, "after_begin")
def _apply_tenant_context(session: Session, transaction, connection) -> None:
    identity: AuthIdentity | None = session.info.get(AUTH_INFO_KEY)
    if identity is None:
        return
    connection.execute(
        _APPLY_CONTEXT_SQL,
        {
            "user_id": str(identity.user_id),
            "company_id": str(identity.company_id) if identity.company_id else "",
        },
    )


@event.listens_for(MaintenAISession, "before_flush")
def _stamp_company_id(session: Session, flush_context, instances) -> None:
    tenant = session.info.get(TENANT_INFO_KEY)
    for obj in session.new:
        if not getattr(type(obj), "__tenant_scoped__", False):
            continue
        if tenant is None:
            # No verified context: leave it to RLS, which rejects the INSERT.
            continue
        current = getattr(obj, "company_id", None)
        if current is None:
            obj.company_id = tenant.company_id
        elif current != tenant.company_id:
            raise CrossTenantWriteError(
                f"{type(obj).__name__} targets a company outside the current tenant context"
            )


def install_pool_guards(engine: Engine) -> None:
    @event.listens_for(engine, "checkin")
    def _clear_session_level_context(dbapi_connection, connection_record) -> None:
        if dbapi_connection is None:
            return
        try:
            with dbapi_connection.cursor() as cursor:
                cursor.execute(_CLEAR_CONTEXT_SQL)
            dbapi_connection.commit()
        except Exception:  # pragma: no cover - defensive; never reuse a dirty connection
            logger.exception("Could not clear tenant context on checkin; discarding connection")
            connection_record.invalidate()


def build_engine(url: str, **overrides) -> Engine:
    settings = get_settings()
    options = {
        "pool_size": settings.db_pool_size,
        "max_overflow": settings.db_max_overflow,
        "pool_timeout": settings.db_pool_timeout_seconds,
        "pool_pre_ping": True,
        "echo": settings.db_echo,
    }
    options.update(overrides)
    engine = create_engine(url, **options)
    install_pool_guards(engine)
    return engine


def build_sessionmaker(engine: Engine) -> sessionmaker[MaintenAISession]:
    return sessionmaker(bind=engine, class_=MaintenAISession, expire_on_commit=False)


@lru_cache
def get_engine() -> Engine:
    return build_engine(str(get_settings().database_url))


@lru_cache
def get_sessionmaker() -> sessionmaker[MaintenAISession]:
    return build_sessionmaker(get_engine())
