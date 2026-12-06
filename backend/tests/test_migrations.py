"""Migrations run on a clean database, downgrade to nothing, re-apply, and match the models."""

from __future__ import annotations

from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text

from tests.conftest import OWNER_URL, _recreate_database, alembic_config


def test_full_upgrade_downgrade_cycle_on_clean_database():
    name = OWNER_URL.database + "_migrations"
    url = OWNER_URL.set(database=name)
    _recreate_database(name)
    cfg = alembic_config(url)

    command.upgrade(cfg, "head")
    command.check(cfg)  # raises if models and migrated schema differ
    command.downgrade(cfg, "base")

    engine = create_engine(url)
    with engine.connect() as conn:
        leftovers = conn.execute(text(
            "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname IN ('public', 'app') AND c.relkind IN ('r', 'v', 'S') "
            "AND c.relname <> 'alembic_version'")).scalar()
        assert leftovers == 0
        assert conn.execute(text("SELECT count(*) FROM pg_namespace WHERE nspname = 'app'")).scalar() == 0
    engine.dispose()

    command.upgrade(cfg, "head")
    engine = create_engine(url)
    with engine.connect() as conn:
        head = ScriptDirectory.from_config(cfg).get_current_head()
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == head
    engine.dispose()
    _drop(name)


def test_migration_chain_is_linear():
    script = ScriptDirectory.from_config(alembic_config(OWNER_URL))
    revisions = list(script.walk_revisions())
    assert len(script.get_heads()) == 1
    assert [r.revision for r in reversed(revisions)] == [f"{n:04d}" for n in range(1, 11)]


def _drop(name: str) -> None:
    from tests.conftest import OWNER_MAINTENANCE_URL

    admin = create_engine(OWNER_MAINTENANCE_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()
