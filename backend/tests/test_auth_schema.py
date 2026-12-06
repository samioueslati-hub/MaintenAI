"""Migration 0010 guards: the auth tables are unreachable for direct writes by the
application role; every change goes through the audited SECURITY DEFINER functions."""

from __future__ import annotations

import psycopg.errors as pg
import pytest
from sqlalchemy import text

from app.db.tenant import anonymous_session, user_session
from tests.factories import raises_pg, register_user

AUTH_TABLES = ("auth_sessions", "refresh_tokens", "auth_throttle")
AUTH_FUNCTIONS = (
    "create_auth_session", "rotate_refresh_token", "auth_session_is_active",
    "revoke_auth_session", "revoke_auth_session_by_refresh", "revoke_user_sessions",
    "auth_throttle_blocked_until", "auth_throttle_hit", "auth_throttle_reset",
)


def test_rls_enabled_and_forced(app_engine):
    with app_engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
            "WHERE relname = ANY(:t) AND relnamespace = 'public'::regnamespace"
        ), {"t": list(AUTH_TABLES)}).all()
    assert {r.relname for r in rows} == set(AUTH_TABLES)
    assert all(r.relrowsecurity and r.relforcerowsecurity for r in rows)


@pytest.mark.parametrize("privilege", ["INSERT", "UPDATE", "DELETE", "TRUNCATE"])
@pytest.mark.parametrize("table", AUTH_TABLES)
def test_app_role_has_no_write_privileges(app_engine, table, privilege):
    with app_engine.connect() as conn:
        assert conn.execute(text("SELECT has_table_privilege('maintenai_app', :t, :p)"),
                            {"t": f"public.{table}", "p": privilege}).scalar() is False


@pytest.mark.parametrize("table", ["refresh_tokens", "auth_throttle"])
def test_app_role_cannot_read_token_or_throttle_tables(table):
    with anonymous_session() as db, raises_pg(pg.InsufficientPrivilege):
        db.execute(text(f"SELECT 1 FROM {table} LIMIT 1"))


def test_direct_session_insert_is_denied(unique):
    user_id = register_user(f"guard-{unique}@test.maintenai.local")
    with user_session(user_id) as db, raises_pg(pg.InsufficientPrivilege):
        db.execute(text("INSERT INTO auth_sessions (user_id, expires_at) VALUES (:u, now() + interval '1 day')"),
                   {"u": user_id})


def test_auth_functions_are_definer_owned_by_security_with_safe_search_path(app_engine):
    with app_engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT p.proname, p.prosecdef, pg_get_userbyid(p.proowner) AS owner, p.proconfig, "
            "has_function_privilege('public', p.oid, 'EXECUTE') AS public_exec "
            "FROM pg_proc p WHERE p.pronamespace = 'app'::regnamespace AND p.proname = ANY(:f)"
        ), {"f": list(AUTH_FUNCTIONS)}).all()
    assert {r.proname for r in rows} == set(AUTH_FUNCTIONS)
    for r in rows:
        assert r.prosecdef and r.owner == "maintenai_security", r.proname
        assert "search_path=pg_catalog, pg_temp" in (r.proconfig or []), r.proname
        assert not r.public_exec, r.proname


def test_revoke_requires_matching_user(unique):
    """revoke_auth_session only affects sessions of app.current_user_id()."""
    a = register_user(f"rev-a-{unique}@test.maintenai.local")
    b = register_user(f"rev-b-{unique}@test.maintenai.local")
    with user_session(a) as db:
        sid = db.execute(text(
            "SELECT app.create_auth_session(:u, repeat('a', 64), now() + interval '1 day', "
            "now() + interval '2 days', NULL, NULL)"), {"u": a}).scalar_one()
    with user_session(b) as db:
        assert db.execute(text("SELECT app.revoke_auth_session(:s, 'logout')"), {"s": sid}).scalar() is False
        assert db.execute(text("SELECT app.auth_session_is_active(:s)"), {"s": sid}).scalar() is False
    with user_session(a) as db:
        assert db.execute(text("SELECT app.auth_session_is_active(:s)"), {"s": sid}).scalar() is True


def test_create_auth_session_rejects_other_users(unique):
    a = register_user(f"cs-a-{unique}@test.maintenai.local")
    b = register_user(f"cs-b-{unique}@test.maintenai.local")
    with user_session(a) as db, raises_pg(pg.InsufficientPrivilege):
        db.execute(text(
            "SELECT app.create_auth_session(:u, repeat('b', 64), now() + interval '1 day', "
            "now() + interval '2 days', NULL, NULL)"), {"u": b})
