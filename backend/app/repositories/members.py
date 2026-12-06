"""Memberships of the current tenant joined with users and roles."""

from __future__ import annotations

import uuid

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.models import CompanyMembership, Role, User


def _base() -> Select:
    return (
        select(CompanyMembership, User, Role)
        .join(User, User.id == CompanyMembership.user_id)
        .join(Role, (Role.company_id == CompanyMembership.company_id)
              & (Role.id == CompanyMembership.role_id))
    )


def page(db: Session, *, status: str | None, role_id: uuid.UUID | None, search: str | None,
         limit: int, offset: int) -> tuple[list[tuple[CompanyMembership, User, Role]], int]:
    query = _base()
    if status:
        query = query.where(CompanyMembership.status == status)
    if role_id:
        query = query.where(CompanyMembership.role_id == role_id)
    if search:
        term = "".join(ch for ch in search.lower() if ch not in "%_\\")
        pattern = f"%{term}%"
        query = query.where(func.lower(User.full_name).like(pattern) | func.lower(User.email).like(pattern))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.execute(
        query.order_by(func.lower(User.full_name), CompanyMembership.id).limit(limit).offset(offset)
    ).tuples().all()
    return list(rows), total


def get(db: Session, membership_id: uuid.UUID) -> tuple[CompanyMembership, User, Role] | None:
    row = db.execute(_base().where(CompanyMembership.id == membership_id)).tuples().one_or_none()
    return row


def get_for_update(db: Session, membership_id: uuid.UUID) -> CompanyMembership | None:
    return db.scalar(
        select(CompanyMembership).where(CompanyMembership.id == membership_id).with_for_update()
    )


def by_email(db: Session, email: str) -> CompanyMembership | None:
    return db.scalar(
        select(CompanyMembership)
        .join(User, User.id == CompanyMembership.user_id)
        .where(func.lower(User.email) == email.strip().lower())
    )


def active_admin_count(db: Session) -> int:
    return db.scalar(
        select(func.count())
        .select_from(CompanyMembership)
        .join(Role, (Role.company_id == CompanyMembership.company_id)
              & (Role.id == CompanyMembership.role_id))
        .where(CompanyMembership.status == "active", Role.template_key == "company_admin")
    ) or 0
