"""Tenant context lifecycle: transaction-local, re-applied per transaction, never leaked
through the connection pool."""

from __future__ import annotations

from sqlalchemy import func, select, text

from app.core.config import get_settings
from app.db.session import build_engine, build_sessionmaker
from app.db.tenant import anonymous_session, current_tenant, tenant_session
from app.models import Equipment
from tests.factories import make_equipment


def _settings(db) -> tuple[str | None, str | None]:
    return db.execute(
        text(
            "SELECT current_setting('app.current_user_id', true), "
            "current_setting('app.current_company_id', true)"
        )
    ).one()


def test_context_does_not_survive_into_the_next_pooled_session(tenant_a):
    engine = build_engine(str(get_settings().database_url), pool_size=1, max_overflow=0)
    factory = build_sessionmaker(engine)
    try:
        with tenant_session(tenant_a.admin.user_id, tenant_a.company_id, session_factory=factory) as db:
            make_equipment(db)
            backend_pid = db.execute(text("SELECT pg_backend_pid()")).scalar()
        with anonymous_session(session_factory=factory) as db:
            assert db.execute(text("SELECT pg_backend_pid()")).scalar() == backend_pid  # same connection
            assert all(v in (None, "") for v in _settings(db))
            assert db.scalar(select(func.count()).select_from(Equipment)) == 0
    finally:
        engine.dispose()


def test_context_is_cleared_even_after_a_failed_transaction(tenant_a):
    engine = build_engine(str(get_settings().database_url), pool_size=1, max_overflow=0)
    factory = build_sessionmaker(engine)
    try:
        try:
            with tenant_session(tenant_a.admin.user_id, tenant_a.company_id, session_factory=factory) as db:
                db.execute(text("SELECT 1/0"))
        except Exception:
            pass
        with anonymous_session(session_factory=factory) as db:
            assert all(v in (None, "") for v in _settings(db))
    finally:
        engine.dispose()


def test_pool_checkin_clears_session_level_settings(tenant_a):
    """Defence in depth: even a (forbidden) non-local SET is wiped on checkin."""
    engine = build_engine(str(get_settings().database_url), pool_size=1, max_overflow=0)
    try:
        with engine.connect() as conn:
            conn.execute(
                text("SELECT set_config('app.current_user_id', :u, false), "
                     "set_config('app.current_company_id', :c, false)"),
                {"u": str(tenant_a.admin.user_id), "c": str(tenant_a.company_id)},
            )
            conn.commit()
        with engine.connect() as conn:
            assert all(v in (None, "") for v in _settings(conn))
            assert conn.execute(text("SELECT app.current_company_id()")).scalar() is None
    finally:
        engine.dispose()


def test_context_is_reapplied_after_an_inner_commit(tenant_a):
    with tenant_session(tenant_a.admin.user_id, tenant_a.company_id) as db:
        make_equipment(db)
        db.commit()  # ends the transaction; SET LOCAL values are gone...
        # ...but after_begin re-applies them to the new transaction.
        assert db.execute(text("SELECT app.current_company_id()")).scalar() == tenant_a.company_id
        assert db.scalar(select(func.count()).select_from(Equipment)) == 1
        make_equipment(db)
    with tenant_session(tenant_a.admin.user_id, tenant_a.company_id) as db:
        assert db.scalar(select(func.count()).select_from(Equipment)) == 2


def test_tenant_context_carries_verified_membership_and_permissions(tenant_a):
    with tenant_session(tenant_a.technician.user_id, tenant_a.company_id) as db:
        ctx = current_tenant(db)
        assert ctx.membership_id == tenant_a.technician.membership_id
        assert ctx.role_name == "Technician"
        assert ctx.has("work_order.execute")
        assert not ctx.has("work_order.manage")
