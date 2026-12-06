"""Idempotent seed of system permissions and role templates.

    uv run python -m app.db.seed

Runs as the schema owner (MAINTENAI_MIGRATION_DATABASE_URL). Safe to re-run: it upserts
the catalogue, reconciles template permissions, then calls app.sync_system_roles() so
every existing company's *system* roles match the templates. Custom roles are untouched.
Permissions removed from the catalogue are reported, not deleted (they may be granted to
custom roles); remove them with an explicit migration.
"""

from __future__ import annotations

import logging
import sys

from sqlalchemy import Engine, create_engine, delete, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.seed_data import PERMISSIONS, ROLE_TEMPLATES
from app.models import Permission, SystemRoleTemplate, SystemRoleTemplatePermission

logger = logging.getLogger("maintenai.seed")


def seed(engine: Engine) -> dict[str, int]:
    with Session(engine) as session, session.begin():
        stmt = insert(Permission).values(
            [{"code": code, "description": desc} for code, desc in PERMISSIONS.items()]
        )
        session.execute(
            stmt.on_conflict_do_update(
                index_elements=[Permission.code],
                set_={"description": stmt.excluded.description},
            )
        )
        stale = session.scalars(
            select(Permission.code).where(Permission.code.not_in(list(PERMISSIONS)))
        ).all()
        for code in stale:
            logger.warning("permission %s is no longer in the catalogue (not deleted)", code)

        tstmt = insert(SystemRoleTemplate).values(
            [
                {"key": key, "name": t["name"], "description": t["description"]}
                for key, t in ROLE_TEMPLATES.items()
            ]
        )
        session.execute(
            tstmt.on_conflict_do_update(
                index_elements=[SystemRoleTemplate.key],
                set_={"name": tstmt.excluded.name, "description": tstmt.excluded.description},
            )
        )

        ids = dict(session.execute(select(Permission.code, Permission.id)).tuples().all())
        for key, template in ROLE_TEMPLATES.items():
            wanted = {ids[code] for code in template["permissions"]}
            session.execute(
                delete(SystemRoleTemplatePermission).where(
                    SystemRoleTemplatePermission.template_key == key,
                    SystemRoleTemplatePermission.permission_id.not_in(wanted),
                )
            )
            session.execute(
                insert(SystemRoleTemplatePermission)
                .values([{"template_key": key, "permission_id": pid} for pid in wanted])
                .on_conflict_do_nothing()
            )

        changed = session.execute(text("SELECT app.sync_system_roles()")).scalar_one()
    return {"permissions": len(PERMISSIONS), "templates": len(ROLE_TEMPLATES), "role_changes": changed}


def main() -> int:
    from app.core.config import get_settings

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    engine = create_engine(str(get_settings().migration_database_url))
    try:
        result = seed(engine)
    finally:
        engine.dispose()
    logger.info("seed complete: %s", result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
