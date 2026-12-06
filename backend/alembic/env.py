"""Alembic environment. Migrations always run as the schema owner (maintenai_owner)."""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool, text

import app.models  # noqa: F401  (registers every table on Base.metadata)
from app.db.base import Base

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# Callers (tests, the autogeneration helper) may inject a URL / metadata subset.
target_metadata = config.attributes.get("target_metadata", Base.metadata)


def _database_url() -> str:
    url = config.attributes.get("database_url")
    if url:
        return str(url)
    from app.core.config import get_settings

    return str(get_settings().migration_database_url)


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_database_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        role = connection.execute(text("SELECT current_user")).scalar_one()
        # End the implicit transaction so Alembic owns (and commits) its own.
        connection.commit()
        if role == "maintenai_app":
            raise RuntimeError(
                "Refusing to run migrations as maintenai_app; use MAINTENAI_MIGRATION_DATABASE_URL "
                "(schema owner)."
            )
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
