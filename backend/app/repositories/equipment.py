"""Equipment, departments, categories and document metadata of the current tenant."""

from __future__ import annotations

import uuid
from typing import TypeVar

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from app.models import Department, Equipment, EquipmentCategory, EquipmentDocument

Group = TypeVar("Group", Department, EquipmentCategory)


def _like(term: str) -> str:
    cleaned = "".join(ch for ch in term.lower() if ch not in "%_\\")
    return f"%{cleaned}%"


# ------------------------------------------------------------------------ departments / categories


def list_groups(db: Session, model: type[Group], *, include_archived: bool) -> list[tuple[Group, int]]:
    fk = Equipment.department_id if model is Department else Equipment.category_id
    counts = (
        select(fk.label("gid"), func.count().label("n"))
        .where(Equipment.archived_at.is_(None), fk.is_not(None))
        .group_by(fk)
        .subquery()
    )
    query = select(model, func.coalesce(counts.c.n, 0)).outerjoin(counts, counts.c.gid == model.id)
    if not include_archived:
        query = query.where(model.archived_at.is_(None))
    rows = db.execute(query.order_by(func.lower(model.name), model.id)).tuples().all()
    return [(group, int(n)) for group, n in rows]


def _locking(query, *, for_update: bool, for_share: bool):
    """Row lock for the read; a locking read also refreshes an already-loaded object,
    since the row may have changed since it was first read in this transaction."""
    if for_update or for_share:
        query = query.with_for_update(read=not for_update).execution_options(populate_existing=True)
    return query


def get_group(db: Session, model: type[Group], group_id: uuid.UUID, *, for_update: bool = False,
              for_share: bool = False) -> Group | None:
    query = select(model).where(model.id == group_id)
    return db.scalar(_locking(query, for_update=for_update, for_share=for_share))


def add(db: Session, obj):
    db.add(obj)
    db.flush()
    db.refresh(obj)
    return obj


def flush_refresh(db: Session, obj):
    db.flush()
    db.refresh(obj)
    return obj


# ------------------------------------------------------------------------ equipment


def _equipment_query() -> Select:
    docs = (
        select(func.count()).where(EquipmentDocument.equipment_id == Equipment.id)
        .correlate(Equipment).scalar_subquery()
    )
    return select(Equipment, docs)


def page(db: Session, *, include_archived: bool, status: str | None, criticality: str | None,
         department_id: uuid.UUID | None, category_id: uuid.UUID | None, search: str | None,
         limit: int, offset: int) -> tuple[list[tuple[Equipment, int]], int]:
    filters = []
    if not include_archived:
        filters.append(Equipment.archived_at.is_(None))
    if status:
        filters.append(Equipment.status == status)
    if criticality:
        filters.append(Equipment.criticality == criticality)
    if department_id:
        filters.append(Equipment.department_id == department_id)
    if category_id:
        filters.append(Equipment.category_id == category_id)
    if search:
        pattern = _like(search)
        filters.append(or_(*(func.lower(col).like(pattern) for col in (
            Equipment.asset_code, Equipment.name, Equipment.serial_number,
            Equipment.manufacturer, Equipment.model, Equipment.location))))
    total = db.scalar(select(func.count()).select_from(Equipment).where(*filters)) or 0
    rows = db.execute(
        _equipment_query().where(*filters)
        .order_by(func.lower(Equipment.asset_code), Equipment.id).limit(limit).offset(offset)
    ).tuples().all()
    return [(e, int(n)) for e, n in rows], total


def get(db: Session, equipment_id: uuid.UUID, *, for_update: bool = False,
        for_share: bool = False) -> Equipment | None:
    query = select(Equipment).where(Equipment.id == equipment_id)
    return db.scalar(_locking(query, for_update=for_update, for_share=for_share))


def by_qr_token(db: Session, token: str) -> Equipment | None:
    return db.scalar(select(Equipment).where(Equipment.qr_token == token))


def document_count(db: Session, equipment_id: uuid.UUID) -> int:
    return db.scalar(select(func.count()).where(EquipmentDocument.equipment_id == equipment_id)) or 0


def groups_by_id(db: Session, model: type[Group], ids: set[uuid.UUID]) -> dict[uuid.UUID, Group]:
    if not ids:
        return {}
    return {g.id: g for g in db.scalars(select(model).where(model.id.in_(ids)))}


# ------------------------------------------------------------------------ documents


def documents(db: Session, equipment_id: uuid.UUID) -> list[EquipmentDocument]:
    return list(db.scalars(
        select(EquipmentDocument).where(EquipmentDocument.equipment_id == equipment_id)
        .order_by(EquipmentDocument.created_at.desc(), EquipmentDocument.id)
    ))


def document(db: Session, equipment_id: uuid.UUID, document_id: uuid.UUID) -> EquipmentDocument | None:
    return db.scalar(select(EquipmentDocument).where(
        EquipmentDocument.id == document_id, EquipmentDocument.equipment_id == equipment_id))


def delete(db: Session, obj) -> None:
    db.delete(obj)
    db.flush()
