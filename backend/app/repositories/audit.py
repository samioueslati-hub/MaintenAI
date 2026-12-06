"""Audit trail (app.record_audit_event takes actor and company from the verified context)."""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session


def record(db: Session, *, action: str, entity_type: str, entity_id: uuid.UUID | None,
           changes: dict[str, Any] | None = None, ip_address: str | None = None) -> uuid.UUID:
    return db.execute(
        text("SELECT app.record_audit_event(:action, :entity_type, :entity_id, "
             "CAST(:changes AS jsonb), CAST(:ip AS inet))"),
        {"action": action, "entity_type": entity_type, "entity_id": entity_id,
         "changes": json.dumps(changes or {}, default=str), "ip": ip_address},
    ).scalar_one()
