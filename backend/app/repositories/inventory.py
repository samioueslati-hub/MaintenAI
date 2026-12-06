"""Spare parts, ledger and intervention parts of the current tenant."""

from __future__ import annotations

import uuid

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from app.models import InterventionPart, InventoryTransaction, SparePart
from app.repositories.equipment import _like, _locking


def get(db: Session, part_id: uuid.UUID, *, for_update: bool = False) -> SparePart | None:
    query = select(SparePart).where(SparePart.id == part_id)
    return db.scalar(_locking(query, for_update=for_update, for_share=False))


def low_stock_condition():
    return SparePart.archived_at.is_(None) & (SparePart.quantity_on_hand <= SparePart.minimum_stock)


def page(db: Session, *, search: str | None, low_stock: bool, include_archived: bool, limit: int, offset: int
         ) -> tuple[list[SparePart], int]:
    query: Select = select(SparePart)
    if not include_archived:
        query = query.where(SparePart.archived_at.is_(None))
    if low_stock:
        query = query.where(low_stock_condition())
    if search:
        pattern = _like(search)
        query = query.where(or_(func.lower(SparePart.part_number).like(pattern),
                                func.lower(SparePart.name).like(pattern),
                                func.lower(SparePart.storage_location).like(pattern)))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(func.lower(SparePart.part_number), SparePart.id).limit(limit).offset(offset))
    return list(rows), total


def has_transactions(db: Session, part_id: uuid.UUID) -> bool:
    return db.scalar(select(InventoryTransaction.id).where(InventoryTransaction.spare_part_id == part_id)
                     .limit(1)) is not None


def transactions(db: Session, part_id: uuid.UUID, *, limit: int, offset: int
                 ) -> tuple[list[InventoryTransaction], int]:
    query = select(InventoryTransaction).where(InventoryTransaction.spare_part_id == part_id)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(InventoryTransaction.created_at.desc(), InventoryTransaction.id.desc())
                      .limit(limit).offset(offset))
    return list(rows), total


def parts_used(db: Session, intervention_id: uuid.UUID) -> list[tuple[InterventionPart, SparePart]]:
    return list(db.execute(
        select(InterventionPart, SparePart).join(SparePart, SparePart.id == InterventionPart.spare_part_id)
        .where(InterventionPart.intervention_id == intervention_id)
        .order_by(InterventionPart.created_at, InterventionPart.id)
    ).tuples())
