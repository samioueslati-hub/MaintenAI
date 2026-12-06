"""Login sessions and refresh tokens (migration 0010 functions)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from sqlalchemy import text
from sqlalchemy.orm import Session


class RotationStatus(StrEnum):
    ROTATED = "rotated"
    CONFLICT = "conflict"
    REUSED_REVOKED = "reused_revoked"
    EXPIRED = "expired"
    INVALID = "invalid"


@dataclass(frozen=True, slots=True)
class RotationResult:
    status: RotationStatus
    session_id: uuid.UUID | None
    user_id: uuid.UUID | None


def create(db: Session, *, user_id: uuid.UUID, refresh_hash: str, refresh_expires_at: datetime,
           session_expires_at: datetime, user_agent: str | None, ip_address: str | None) -> uuid.UUID:
    return db.execute(
        text(
            "SELECT app.create_auth_session(:user_id, :refresh_hash, :refresh_expires_at, "
            ":session_expires_at, :user_agent, CAST(:ip AS inet))"
        ),
        {
            "user_id": user_id,
            "refresh_hash": refresh_hash,
            "refresh_expires_at": refresh_expires_at,
            "session_expires_at": session_expires_at,
            "user_agent": user_agent,
            "ip": ip_address,
        },
    ).scalar_one()


def rotate(db: Session, *, old_hash: str, new_hash: str, new_expires_at: datetime,
           grace: timedelta) -> RotationResult:
    row = db.execute(
        text("SELECT status, session_id, user_id FROM app.rotate_refresh_token(:old, :new, :exp, :grace)"),
        {"old": old_hash, "new": new_hash, "exp": new_expires_at, "grace": grace},
    ).one()
    return RotationResult(RotationStatus(row.status), row.session_id, row.user_id)


def is_active(db: Session, session_id: uuid.UUID) -> bool:
    """Requires app.current_user_id to be set (user or tenant session)."""
    return bool(db.execute(text("SELECT app.auth_session_is_active(:sid)"), {"sid": session_id}).scalar())


def revoke(db: Session, session_id: uuid.UUID, reason: str) -> bool:
    return bool(
        db.execute(text("SELECT app.revoke_auth_session(:sid, :reason)"),
                   {"sid": session_id, "reason": reason}).scalar()
    )


def revoke_by_refresh(db: Session, refresh_hash: str, reason: str) -> bool:
    return bool(
        db.execute(text("SELECT app.revoke_auth_session_by_refresh(:h, :reason)"),
                   {"h": refresh_hash, "reason": reason}).scalar()
    )


def revoke_all(db: Session, *, except_session_id: uuid.UUID | None, reason: str) -> int:
    return int(
        db.execute(text("SELECT app.revoke_user_sessions(:sid, :reason)"),
                   {"sid": except_session_id, "reason": reason}).scalar_one()
    )
