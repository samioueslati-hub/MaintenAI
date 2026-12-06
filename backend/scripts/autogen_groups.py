"""One-off developer helper used to produce the initial table migrations 0002-0008.

For each migration group (app.models.MIGRATION_GROUPS) it autogenerates a revision whose
target metadata contains that group plus all earlier groups, then upgrades, so each
revision contains exactly one group's tables in dependency order. The generated files
were then completed by hand with functions, triggers and comments.

Not needed for normal development: use ``alembic revision --autogenerate`` instead.

    uv run python scripts/autogen_groups.py <scratch_database_url>
"""

from __future__ import annotations

import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import MetaData

import app.models  # noqa: F401
from app.db.base import NAMING_CONVENTION, Base
from app.models import MIGRATION_GROUPS

ROOT = Path(__file__).resolve().parents[1]


def main(url: str) -> None:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["database_url"] = url
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "0001")

    included: list[str] = []
    for number, (group, tables) in enumerate(MIGRATION_GROUPS.items(), start=2):
        included.extend(tables)
        subset = MetaData(naming_convention=NAMING_CONVENTION)
        for name in included:
            Base.metadata.tables[name].to_metadata(subset)
        cfg.attributes["target_metadata"] = subset
        rev = f"{number:04d}"
        command.revision(cfg, message=group, autogenerate=True, rev_id=rev)
        command.upgrade(cfg, rev)


if __name__ == "__main__":
    main(sys.argv[1])
