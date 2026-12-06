"""Members as they appear on maintenance records (requesters, assignees, technicians),
notifications to them, and the status-change note read by the history triggers."""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models import CompanyMembership, Permission, RolePermission, User


def names(db: Session, membership_ids: Iterable[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    """membership id -> user's full name, for the ids that exist in this company."""
    ids = {i for i in membership_ids if i is not None}
    if not ids:
        return {}
    rows = db.execute(
        select(CompanyMembership.id, User.full_name)
        .join(User, User.id == CompanyMembership.user_id)
        .where(CompanyMembership.id.in_(ids))
    ).all()
    return {membership_id: name for membership_id, name in rows}


def _with_permission(codes: Iterable[str]):
    return (
        select(CompanyMembership.id)
        .join(RolePermission, (RolePermission.company_id == CompanyMembership.company_id)
              & (RolePermission.role_id == CompanyMembership.role_id))
        .join(Permission, Permission.id == RolePermission.permission_id)
        .where(CompanyMembership.status == "active", Permission.code.in_(list(codes)))
    )


def has_any_permission(db: Session, membership_id: uuid.UUID, codes: Iterable[str]) -> bool:
    """True if the membership is active in this company and its role grants one of ``codes``."""
    query = _with_permission(codes).where(CompanyMembership.id == membership_id).limit(1)
    return db.scalar(query) is not None


def holders_of(db: Session, code: str) -> list[uuid.UUID]:
    """Active memberships whose role grants ``code``."""
    return list(db.scalars(_with_permission([code]).distinct()))


def notify(db: Session, membership_id: uuid.UUID, kind: str, title: str, message: str | None,
           entity_type: str, entity_id: uuid.UUID) -> None:
    """In-app notification (app.create_notification checks the recipient is a member)."""
    db.execute(
        text("SELECT app.create_notification(:m, :t, :title, :msg, :et, :eid)"),
        {"m": membership_id, "t": kind, "title": title[:200], "msg": message, "et": entity_type,
         "eid": entity_id},
    )


def set_status_note(db: Session, note: str | None) -> None:
    """Note recorded with the next status change by the history triggers (transaction-local;
    call again with None after the change so it does not leak onto a later one)."""
    db.execute(text("SELECT set_config('app.status_change_note', :note, true)"), {"note": note or ""})
