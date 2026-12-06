"""Interventions (work actually performed on a work order) and equipment maintenance history.

Recording an intervention needs ``intervention.record`` and the right to work on the work
order (``work_order.manage``, or ``work_order.execute`` and assigned). The work order must
be in progress or on hold. Interventions are historical records: no DELETE (no grant), and
they can only be edited while their work order is open, by their author or a manager."""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.errors import AppError, Forbidden, NotFound
from app.db.tenant import TenantContext
from app.models import Intervention
from app.repositories import audit, people
from app.repositories import work_orders as repo
from app.schemas.work_orders import (
    EquipmentHistory,
    HistoryEntry,
    HistoryTotals,
    InterventionCreate,
    InterventionRead,
    InterventionUpdate,
)
from app.services import work_order_service as wo
from app.services.equipment_service import _load as load_equipment
from app.services.maintenance_common import CLOCK_SKEW, ensure_executor, equipment_ref, person


class TimestampInFuture(AppError):
    status, code, detail = 422, "timestamp_in_future", "Intervention times cannot be in the future."


class InvalidTimeRange(AppError):
    status, code, detail = 422, "invalid_time_range", "completed_at cannot be before started_at."


class InterventionNotFound(NotFound):
    code = "intervention_not_found"
    detail = "The intervention was not found on this work order."


def _reads(db: Session, rows: list[Intervention]) -> list[InterventionRead]:
    names = people.names(db, (i.performed_by_membership_id for i in rows))
    parts = repo.parts_costs(db, {i.id for i in rows})
    return [InterventionRead(
        id=i.id, work_order_id=i.work_order_id, performed_by=person(names, i.performed_by_membership_id),
        work_performed=i.work_performed, failure_symptoms=i.failure_symptoms, root_cause=i.root_cause,
        started_at=i.started_at, completed_at=i.completed_at, labor_minutes=i.labor_minutes,
        labor_cost=i.labor_cost, other_cost=i.other_cost, parts_cost=parts.get(i.id, Decimal(0)),
        created_at=i.created_at, updated_at=i.updated_at) for i in rows]


def _check_times(db: Session, started_at, completed_at) -> None:
    limit = repo.db_now(db) + CLOCK_SKEW
    if started_at > limit or (completed_at is not None and completed_at > limit):
        raise TimestampInFuture()
    if completed_at is not None and completed_at < started_at:
        raise InvalidTimeRange()


def _minutes(started_at, completed_at) -> int | None:
    if completed_at is None:
        return None
    return int((completed_at - started_at).total_seconds() // 60)


def list_interventions(db: Session, work_order_id: uuid.UUID) -> list[InterventionRead]:
    wo.load(db, work_order_id)
    return _reads(db, repo.interventions(db, work_order_id))


def record(db: Session, ctx: TenantContext, work_order_id: uuid.UUID, data: InterventionCreate,
           ip: str | None) -> InterventionRead:
    work_order = wo.load_for_work(db, ctx, work_order_id)  # locked: status cannot change meanwhile
    if work_order.status not in wo.WORKING:
        raise wo.NotInProgress()
    performer = data.performed_by_membership_id or ctx.membership_id
    if performer != ctx.membership_id:
        ctx.require("work_order.manage")
        ensure_executor(db, performer)
    _check_times(db, data.started_at, data.completed_at)
    intervention = Intervention(
        work_order_id=work_order.id, performed_by_membership_id=performer, work_performed=data.work_performed,
        failure_symptoms=data.failure_symptoms, root_cause=data.root_cause, started_at=data.started_at,
        completed_at=data.completed_at,
        labor_minutes=data.labor_minutes if data.labor_minutes is not None
        else _minutes(data.started_at, data.completed_at),
        labor_cost=data.labor_cost, other_cost=data.other_cost)
    db.add(intervention)
    db.flush()
    db.refresh(intervention)
    audit.record(db, action="intervention.recorded", entity_type="intervention", entity_id=intervention.id,
                 changes={"work_order_id": work_order.id, "performed_by": performer,
                          "labor_minutes": intervention.labor_minutes}, ip_address=ip)
    return _reads(db, [intervention])[0]


def update(db: Session, ctx: TenantContext, work_order_id: uuid.UUID, intervention_id: uuid.UUID,
           data: InterventionUpdate, ip: str | None) -> InterventionRead:
    work_order = wo.load(db, work_order_id)
    intervention = repo.intervention(db, work_order.id, intervention_id)
    if intervention is None:
        raise InterventionNotFound()
    if not ctx.has("work_order.manage") and intervention.performed_by_membership_id != ctx.membership_id:
        raise Forbidden("Only the technician who recorded it or a manager can edit an intervention.",
                        code="not_intervention_author")
    work_order = wo.load_for_work(db, ctx, work_order_id)
    intervention = repo.intervention(db, work_order.id, intervention_id, for_update=True)
    fields = data.model_fields_set
    started_at = data.started_at if "started_at" in fields else intervention.started_at
    completed_at = data.completed_at if "completed_at" in fields else intervention.completed_at
    if fields & {"started_at", "completed_at"}:
        _check_times(db, started_at, completed_at)
    changes = {}
    for field in fields:
        value = getattr(data, field)
        if getattr(intervention, field) != value:
            changes[field] = {"from": getattr(intervention, field), "to": value}
            setattr(intervention, field, value)
    if fields & {"started_at", "completed_at"} and "labor_minutes" not in fields:
        intervention.labor_minutes = _minutes(started_at, completed_at)
    if changes:
        db.flush()
        db.refresh(intervention)
        audit.record(db, action="intervention.updated", entity_type="intervention", entity_id=intervention.id,
                     changes=changes, ip_address=ip)
    return _reads(db, [intervention])[0]


# ------------------------------------------------------------------------ equipment history


def equipment_history(db: Session, equipment_id: uuid.UUID, *, limit: int, offset: int) -> EquipmentHistory:
    """All work orders of one equipment (archived equipment included), newest first, with
    intervention totals. Derived from work_orders -> interventions -> intervention_parts."""
    equipment = load_equipment(db, equipment_id)
    rows, totals = repo.equipment_history(db, equipment.id, limit=limit, offset=offset)
    names = people.names(db, (m for r in rows for m in r["technicians"]))
    items = [HistoryEntry(
        work_order_id=r["id"], reference=r["reference"], title=r["title"], work_type=r["work_type"],
        status=r["status"], request_reference=r["request_reference"], plan_id=r["plan_id"],
        created_at=r["created_at"], started_at=r["started_at"], completed_at=r["completed_at"],
        completion_summary=r["completion_summary"], interventions=r["interventions"],
        labor_minutes=r["labor_minutes"], labor_cost=r["labor_cost"], other_cost=r["other_cost"],
        parts_cost=r["parts_cost"],
        technicians=[person(names, m) for m in sorted(r["technicians"], key=lambda m: names.get(m, ""))],
    ) for r in rows]
    return EquipmentHistory(equipment=equipment_ref(equipment), totals=HistoryTotals(**totals), items=items,
                            total=totals["work_orders"], limit=limit, offset=offset)
