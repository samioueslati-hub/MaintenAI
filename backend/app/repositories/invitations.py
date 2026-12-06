"""Invitations of the current tenant (RLS: requires user.manage since migration 0011)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from app.models import CompanyInvitation, Role


def page(db: Session, *, pending_only: bool, limit: int, offset: int
         ) -> tuple[list[tuple[CompanyInvitation, Role]], int]:
    query = select(CompanyInvitation, Role).join(
        Role, (Role.company_id == CompanyInvitation.company_id) & (Role.id == CompanyInvitation.role_id)
    )
    if pending_only:
        query = query.where(CompanyInvitation.accepted_at.is_(None),
                            CompanyInvitation.revoked_at.is_(None),
                            CompanyInvitation.expires_at > func.now())
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.execute(
        query.order_by(CompanyInvitation.created_at.desc(), CompanyInvitation.id)
        .limit(limit).offset(offset)
    ).tuples().all()
    return list(rows), total


def get(db: Session, invitation_id: uuid.UUID, *, for_update: bool = False) -> CompanyInvitation | None:
    query = select(CompanyInvitation).where(CompanyInvitation.id == invitation_id)
    return db.scalar(query.with_for_update() if for_update else query)


def open_for_email(db: Session, email: str) -> list[CompanyInvitation]:
    """Not accepted, not revoked (expired ones included: they still hold the unique slot)."""
    return list(db.scalars(
        select(CompanyInvitation)
        .where(func.lower(CompanyInvitation.email) == email.strip().lower(),
               CompanyInvitation.accepted_at.is_(None),
               CompanyInvitation.revoked_at.is_(None))
        .with_for_update()
    ))


def create(db: Session, *, email: str, role_id: uuid.UUID, invited_by: uuid.UUID,
           token_hash: str, expires_at: datetime) -> CompanyInvitation:
    invitation = CompanyInvitation(email=email, role_id=role_id, invited_by_membership_id=invited_by,
                                   token_hash=token_hash, expires_at=expires_at)
    db.add(invitation)
    db.flush()
    db.refresh(invitation)
    return invitation


def revoke(db: Session, invitation_id: uuid.UUID) -> None:
    db.execute(update(CompanyInvitation).where(CompanyInvitation.id == invitation_id)
               .values(revoked_at=func.now()))


def accept(db: Session, token_hash: str) -> uuid.UUID:
    return db.execute(text("SELECT app.accept_company_invitation(:h)"), {"h": token_hash}).scalar_one()
