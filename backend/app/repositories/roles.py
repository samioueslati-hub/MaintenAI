"""Roles and permissions of the current tenant (RLS: roles_* / role_permissions_* policies)."""

from __future__ import annotations

import uuid

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models import CompanyInvitation, CompanyMembership, Permission, Role, RolePermission


def all_permissions(db: Session) -> list[Permission]:
    return list(db.scalars(select(Permission).order_by(Permission.code)))


def permission_ids(db: Session, codes: set[str]) -> dict[str, uuid.UUID]:
    if not codes:
        return {}
    rows = db.execute(select(Permission.code, Permission.id).where(Permission.code.in_(codes)))
    return dict(rows.tuples().all())


def get(db: Session, role_id: uuid.UUID) -> Role | None:
    return db.scalar(select(Role).where(Role.id == role_id))


def list_with_counts(db: Session) -> list[tuple[Role, int]]:
    counts = (
        select(CompanyMembership.role_id, func.count().label("n"))
        .group_by(CompanyMembership.role_id)
        .subquery()
    )
    rows = db.execute(
        select(Role, func.coalesce(counts.c.n, 0))
        .outerjoin(counts, counts.c.role_id == Role.id)
        .order_by(Role.is_system.desc(), func.lower(Role.name))
    )
    return [(role, int(n)) for role, n in rows.tuples()]


def permissions_by_role(db: Session, role_ids: list[uuid.UUID]) -> dict[uuid.UUID, set[str]]:
    result: dict[uuid.UUID, set[str]] = {rid: set() for rid in role_ids}
    if not role_ids:
        return result
    rows = db.execute(
        select(RolePermission.role_id, Permission.code)
        .join(Permission, Permission.id == RolePermission.permission_id)
        .where(RolePermission.role_id.in_(role_ids))
    )
    for role_id, code in rows.tuples():
        result[role_id].add(code)
    return result


def permissions_of(db: Session, role_id: uuid.UUID) -> set[str]:
    return permissions_by_role(db, [role_id])[role_id]


def member_count(db: Session, role_id: uuid.UUID) -> int:
    return db.scalar(select(func.count()).where(CompanyMembership.role_id == role_id)) or 0


def invitation_count(db: Session, role_id: uuid.UUID) -> int:
    """Invitations of any state reference their role (history is kept), so they block
    deletion just like memberships do."""
    return db.scalar(select(func.count()).where(CompanyInvitation.role_id == role_id)) or 0


def create(db: Session, *, name: str, description: str | None) -> Role:
    role = Role(name=name, description=description, is_system=False)
    db.add(role)
    db.flush()
    return role


def set_permissions(db: Session, role: Role, permission_ids_: list[uuid.UUID]) -> None:
    db.execute(delete(RolePermission).where(RolePermission.role_id == role.id))
    db.add_all(RolePermission(role_id=role.id, permission_id=pid) for pid in permission_ids_)
    db.flush()


def delete_role(db: Session, role: Role) -> None:
    db.delete(role)
    db.flush()
