"""Test harness.

* A throw-away database (MAINTENAI_TEST_DATABASE_NAME) is dropped and recreated once per
  run by the schema owner, migrated to head with Alembic and seeded.
* Every test then talks to it as ``maintenai_app`` - the same non-superuser, non-BYPASSRLS
  role the application uses. A guard fails the run if that is not the case.
* A superuser connection exists ONLY to stage states the application deliberately cannot
  reach yet (suspending a company, deactivating a user - future platform-admin features).
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

# Test-only settings, applied before the settings are first read. Real environment
# variables still win over backend/.env, so these are deterministic.
os.environ.update(
    {
        "MAINTENAI_ENVIRONMENT": "test",
        "MAINTENAI_COOKIE_SECURE": "true",
        "MAINTENAI_CORS_ORIGINS": "https://app.maintenai-test.com",
        "MAINTENAI_TRUSTED_PROXIES": "",
        # Cheap Argon2 parameters keep the API suite fast; production uses the defaults.
        "MAINTENAI_ARGON2_TIME_COST": "1",
        "MAINTENAI_ARGON2_MEMORY_COST_KIB": "8192",
        "MAINTENAI_ARGON2_PARALLELISM": "1",
    }
)

from app.core.config import get_settings  # noqa: E402

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_base = get_settings()
TEST_DB = _base.test_database_name
OWNER_URL = make_url(str(_base.migration_database_url)).set(database=TEST_DB)
APP_URL = make_url(str(_base.database_url)).set(database=TEST_DB)
OWNER_MAINTENANCE_URL = make_url(str(_base.migration_database_url)).set(database="postgres")

# Point the application's default engine at the test database.
os.environ["MAINTENAI_DATABASE_URL"] = APP_URL.render_as_string(hide_password=False)
os.environ["MAINTENAI_MIGRATION_DATABASE_URL"] = OWNER_URL.render_as_string(hide_password=False)

from app.db import session as db_session  # noqa: E402

get_settings.cache_clear()
db_session.get_engine.cache_clear()
db_session.get_sessionmaker.cache_clear()


def _recreate_database(name: str) -> None:
    admin = create_engine(OWNER_MAINTENANCE_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    admin.dispose()


def alembic_config(url) -> Config:
    cfg = Config(os.path.join(BACKEND_DIR, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(BACKEND_DIR, "alembic"))
    cfg.attributes["database_url"] = url.render_as_string(hide_password=False)
    cfg.attributes["configure_logger"] = False
    return cfg


@pytest.fixture(scope="session", autouse=True)
def database() -> Iterator[None]:
    _recreate_database(TEST_DB)
    command.upgrade(alembic_config(OWNER_URL), "head")

    from app.db.seed import seed

    owner = create_engine(OWNER_URL)
    seed(owner)
    owner.dispose()
    yield
    db_session.get_engine().dispose()


@pytest.fixture(scope="session", autouse=True)
def app_engine(database) -> Engine:
    """Autouse guard: the whole suite fails unless it runs as maintenai_app."""
    engine = db_session.get_engine()
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT current_user, r.rolsuper, r.rolbypassrls FROM pg_roles r "
                "WHERE r.rolname = current_user"
            )
        ).one()
    assert row.current_user == "maintenai_app", "tests must run as the application role"
    assert not row.rolsuper and not row.rolbypassrls
    return engine


@pytest.fixture(scope="session")
def sf(app_engine):
    return db_session.get_sessionmaker()


@pytest.fixture(scope="session")
def superuser_engine(database) -> Iterator[Engine]:
    """Staging only (see module docstring). Never used to assert application behaviour."""
    if _base.test_superuser_url is None:
        pytest.skip("MAINTENAI_TEST_SUPERUSER_URL not configured")
    url = make_url(str(_base.test_superuser_url)).set(database=TEST_DB)
    engine = create_engine(url)
    yield engine
    engine.dispose()


@pytest.fixture
def unique() -> str:
    return uuid.uuid4().hex[:10]


# Fixtures building tenants live in tests/factories.py
pytest_plugins = ["tests.factories"]
