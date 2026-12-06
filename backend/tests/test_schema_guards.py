"""Structural guards: fail loudly if a future migration forgets a security step."""

from __future__ import annotations

from sqlalchemy import text

from app.db.base import Base
from app.models import MIGRATION_GROUPS


def _q(engine, sql):
    with engine.connect() as conn:
        return conn.execute(text(sql)).all()


def test_every_company_owned_table_has_forced_rls_and_a_policy(app_engine):
    rows = _q(app_engine, """
        SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,
               (SELECT count(*) FROM pg_policies p WHERE p.schemaname = 'public' AND p.tablename = c.relname)
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind = 'r'
          AND EXISTS (SELECT 1 FROM information_schema.columns col
                      WHERE col.table_schema = 'public' AND col.table_name = c.relname
                        AND col.column_name = 'company_id')
    """)
    assert len(rows) >= 30
    problems = [r for r in rows if not (r[1] and r[2] and r[3] > 0)]
    assert problems == []


def test_every_company_owned_model_uses_the_tenant_mixin():
    for table in Base.metadata.tables.values():
        if "company_id" in table.c and table.name != "companies":
            assert table.c.company_id.nullable is False, table.name


def test_migration_groups_cover_every_table():
    grouped = {t for tables in MIGRATION_GROUPS.values() for t in tables}
    assert grouped == set(Base.metadata.tables)


def test_no_app_function_is_executable_by_public(app_engine):
    rows = _q(app_engine, """
        SELECT p.oid::regprocedure::text
        FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname = 'app'
          AND (p.proacl IS NULL OR has_function_privilege('public', p.oid, 'EXECUTE'))
    """)
    assert rows == []


def test_security_definer_functions_are_hardened(app_engine):
    rows = _q(app_engine, """
        SELECT p.oid::regprocedure::text, pg_get_userbyid(p.proowner), p.proconfig
        FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname = 'app' AND p.prosecdef
    """)
    assert len(rows) >= 10
    for name, owner, config in rows:
        assert owner == "maintenai_security", name
        assert config and "search_path=pg_catalog, pg_temp" in config, name


def test_application_role_owns_nothing_and_cannot_create(app_engine):
    rows = _q(app_engine, """
        SELECT count(*) FROM pg_class c WHERE c.relowner = 'maintenai_app'::regrole
        UNION ALL
        SELECT count(*) FROM pg_proc p WHERE p.proowner = 'maintenai_app'::regrole
    """)
    assert [r[0] for r in rows] == [0, 0]
    with app_engine.connect() as conn:
        assert conn.execute(text("SELECT has_schema_privilege('public', 'CREATE')")).scalar() is False
        assert conn.execute(text("SELECT has_schema_privilege('app', 'CREATE')")).scalar() is False


def test_no_column_grant_lets_the_app_change_tenant_or_identity(app_engine):
    rows = _q(app_engine, """
        SELECT table_name, column_name FROM information_schema.column_privileges
        WHERE grantee = 'maintenai_app' AND privilege_type = 'UPDATE'
          AND column_name IN ('id', 'company_id', 'created_at', 'quantity_on_hand', 'reference')
    """)
    assert rows == []
