"""Equipment downtime events.

Intervals of one equipment item never overlap (exclusion constraint
``ex_equipment_downtime_events_no_overlap`` -> ``409 downtime_overlap``), so availability
never double counts. Events are history: no DELETE (no grant); they are corrected by
editing. Recording needs ``work_order.manage``."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError, NotFound
from app.db.tenant import TenantContext
from app.models import EquipmentDowntimeEvent, WorkOrder
from app.repositories import audit, people
from app.repositories.equipment import _locking
from app.repositories.work_orders import db_now
from app.schemas.common import Page, PageParams
from app.schemas.downtime import DowntimeCreate, DowntimeRead, DowntimeUpdate
from app.services.equipment_service import _load as load_equipment
from app.services.maintenance_common import CLOCK_SKEW, active_equipment, person


class DowntimeNotFound(NotFound):
    code, detail = "downtime_not_found", "The downtime event was not found on this equipment."


class InvalidDowntime(AppError):
    status, code = 422, "invalid_downtime"


class InvalidWorkOrder(AppError):
    status, code = 422, "invalid_work_order"
    detail = "The work order does not exist in this company or is for another equipment item."


def _reads(db: Session, rows: list[EquipmentDowntimeEvent]) -> list[DowntimeRead]:
    now = db_now(db)
    names = people.names(db, (r.recorded_by_membership_id for r in rows))
    return [DowntimeRead(
        id=r.id, equipment_id=r.equipment_id, work_order_id=r.work_order_id, started_at=r.started_at,
        ended_at=r.ended_at, is_ongoing=r.ended_at is None,
        duration_minutes=max(0, int(((r.ended_at or now) - r.started_at).total_seconds() // 60)),
        is_planned=r.is_planned, reason=r.reason, recorded_by=person(names, r.recorded_by_membership_id),
        created_at=r.created_at, updated_at=r.updated_at) for r in rows]


def _check(db: Session, event: EquipmentDowntimeEvent) -> None:
    limit = db_now(db) + CLOCK_SKEW
    if event.started_at > limit or (event.ended_at is not None and event.ended_at > limit):
        raise InvalidDowntime("Downtime cannot be recorded in the future.")
    if event.ended_at is not None and event.ended_at <= event.started_at:
        raise InvalidDowntime("ended_at must be after started_at.")
    if event.work_order_id is not None:
        equipment_id = db.scalar(select(WorkOrder.equipment_id).where(WorkOrder.id == event.work_order_id))
        if equipment_id != event.equipment_id:
            raise InvalidWorkOrder()


def list_events(db: Session, equipment_id: uuid.UUID, *, page: PageParams) -> Page[DowntimeRead]:
    load_equipment(db, equipment_id)
    query = select(EquipmentDowntimeEvent).where(EquipmentDowntimeEvent.equipment_id == equipment_id)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = list(db.scalars(query.order_by(EquipmentDowntimeEvent.started_at.desc(), EquipmentDowntimeEvent.id)
                           .limit(page.limit).offset(page.offset)))
    return Page(items=_reads(db, rows), total=total, limit=page.limit, offset=page.offset)


def record(db: Session, ctx: TenantContext, equipment_id: uuid.UUID, data: DowntimeCreate,
           ip: str | None) -> DowntimeRead:
    active_equipment(db, equipment_id)
    event = EquipmentDowntimeEvent(
        equipment_id=equipment_id, work_order_id=data.work_order_id, started_at=data.started_at,
        ended_at=data.ended_at, is_planned=data.is_planned, reason=data.reason,
        recorded_by_membership_id=ctx.membership_id)
    _check(db, event)
    db.add(event)
    db.flush()  # overlap -> 409 downtime_overlap
    db.refresh(event)
    audit.record(db, action="downtime.recorded", entity_type="equipment", entity_id=equipment_id,
                 changes={"downtime_id": str(event.id), **data.model_dump(mode="json")}, ip_address=ip)
    return _reads(db, [event])[0]


def update(db: Session, equipment_id: uuid.UUID, event_id: uuid.UUID, data: DowntimeUpdate,
           ip: str | None) -> DowntimeRead:
    load_equipment(db, equipment_id)
    event = db.scalar(_locking(
        select(EquipmentDowntimeEvent).where(EquipmentDowntimeEvent.id == event_id,
                                             EquipmentDowntimeEvent.equipment_id == equipment_id),
        for_update=True, for_share=False))
    if event is None:
        raise DowntimeNotFound()
    fields = data.model_dump(exclude_unset=True)
    for name, value in fields.items():
        setattr(event, name, value)
    _check(db, event)
    db.flush()
    db.refresh(event)
    audit.record(db, action="downtime.updated", entity_type="equipment", entity_id=equipment_id,
                 changes={"downtime_id": str(event.id), **data.model_dump(mode="json", exclude_unset=True)},
                 ip_address=ip)
    return _reads(db, [event])[0]
