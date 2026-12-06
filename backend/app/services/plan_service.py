"""Preventive maintenance plans and generation of their work orders.

* A plan recurs every ``interval_value`` days / weeks / months / quarters / years (or N
  days for ``custom_days``), anchored on ``start_date`` (see :mod:`recurrence`).
* ``next_due_date`` is the next occurrence without a generated work order. Generation
  calls ``app.create_work_order_from_plan`` (idempotent per occurrence: UNIQUE(plan_id,
  plan_due_date)), which copies the checklist and assigns the plan's technician, then
  advances ``next_due_date``.
* ``generate-due`` runs for every due plan. Missed occurrences do not flood the backlog:
  only the most recent overdue occurrence of a plan gets a work order; the others are
  counted as skipped. Occurrences from today to ``through`` (at most 31 days ahead) are
  generated in full. A scheduler can call the same service later.
* Plans with generated work orders cannot be deleted (history); deactivate them instead."""

from __future__ import annotations

import uuid
from datetime import date, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import AppError, Conflict, NotFound
from app.db.tenant import TenantContext
from app.models import MaintenancePlan, MaintenancePlanTask, WorkOrder
from app.repositories import audit, people
from app.repositories import maintenance as repo
from app.schemas.common import Page, PageParams
from app.schemas.maintenance import (
    GeneratedWorkOrder,
    GenerateResult,
    PlanCreate,
    PlanRead,
    PlanTaskInput,
    PlanTaskRead,
    PlanUpdate,
)
from app.services import recurrence
from app.services.maintenance_common import (
    active_equipment,
    company_today,
    ensure_executor,
    equipment_ref,
    person,
)

MAX_AHEAD = timedelta(days=31)
MAX_PER_PLAN = 62  # occurrences generated for one plan in one run (daily plan, 31 days + margin)


class PlanNotFound(NotFound):
    code = "maintenance_plan_not_found"
    detail = "The maintenance plan was not found in this company."


class PlanInactive(Conflict):
    code = "maintenance_plan_inactive"
    detail = "The plan is inactive; activate it first."


class NotAnOccurrence(AppError):
    status, code = 422, "not_a_plan_occurrence"
    detail = "The date is not an occurrence of the plan's schedule."


class TooFarAhead(AppError):
    status, code = 422, "generation_horizon_exceeded"
    detail = "Work orders can be generated at most 31 days ahead."


def _load(db: Session, plan_id: uuid.UUID, *, for_update: bool = False) -> MaintenancePlan:
    plan = repo.get_plan(db, plan_id, for_update=for_update)
    if plan is None:
        raise PlanNotFound()
    return plan


def _reads(db: Session, plans: list[MaintenancePlan]) -> list[PlanRead]:
    ids = {p.id for p in plans}
    equipment = repo.equipment_by_id(db, {p.equipment_id for p in plans})
    tasks = repo.plan_tasks(db, ids)
    counts = repo.plan_work_order_counts(db, ids)
    names = people.names(db, (p.assigned_membership_id for p in plans))
    return [PlanRead(
        id=p.id, equipment=equipment_ref(equipment[p.equipment_id]), name=p.name, description=p.description,
        frequency=p.frequency, interval_value=p.interval_value, start_date=p.start_date,
        next_due_date=p.next_due_date, assigned_to=person(names, p.assigned_membership_id), is_active=p.is_active,
        tasks=[PlanTaskRead(id=t.id, sequence_number=t.sequence_number, description=t.description)
               for t in tasks[p.id]],
        work_order_count=counts.get(p.id, 0), created_at=p.created_at, updated_at=p.updated_at) for p in plans]


def _read(db: Session, plan: MaintenancePlan) -> PlanRead:
    return _reads(db, [plan])[0]


def _replace_tasks(db: Session, plan: MaintenancePlan, tasks: list[PlanTaskInput]) -> None:
    """Generated work orders keep their own snapshot, so replacing the checklist never
    changes history."""
    for task in repo.plan_tasks(db, {plan.id})[plan.id]:
        db.delete(task)
    db.flush()
    for number, task in enumerate(tasks, start=1):
        db.add(MaintenancePlanTask(plan_id=plan.id, description=task.description, sequence_number=number))
    db.flush()


# ------------------------------------------------------------------------ CRUD


def list_plans(db: Session, *, page: PageParams, equipment_id: uuid.UUID | None, is_active: bool | None,
               due_before: date | None, search: str | None) -> Page[PlanRead]:
    rows, total = repo.plan_page(db, equipment_id=equipment_id, is_active=is_active, due_before=due_before,
                                 search=search, limit=page.limit, offset=page.offset)
    return Page[PlanRead](items=_reads(db, rows), total=total, limit=page.limit, offset=page.offset)


def get_plan(db: Session, plan_id: uuid.UUID) -> PlanRead:
    return _read(db, _load(db, plan_id))


def _check_due_date(plan_frequency: str, interval: int, start: date, next_due: date) -> None:
    if not recurrence.is_occurrence(plan_frequency, interval, start, next_due):
        raise NotAnOccurrence("next_due_date must be an occurrence of the schedule (on or after start_date).")


def create_plan(db: Session, data: PlanCreate, ip: str | None) -> PlanRead:
    equipment = active_equipment(db, data.equipment_id)
    if data.assigned_membership_id is not None:
        ensure_executor(db, data.assigned_membership_id)
    if data.next_due_date is None:
        next_due = recurrence.first_on_or_after(data.frequency, data.interval_value, data.start_date,
                                                company_today(db))
    else:
        next_due = data.next_due_date
        _check_due_date(data.frequency, data.interval_value, data.start_date, next_due)
    plan = MaintenancePlan(equipment_id=equipment.id, name=data.name, description=data.description,
                           frequency=data.frequency, interval_value=data.interval_value, start_date=data.start_date,
                           next_due_date=next_due, assigned_membership_id=data.assigned_membership_id)
    db.add(plan)
    db.flush()
    _replace_tasks(db, plan, data.tasks)
    db.refresh(plan)
    audit.record(db, action="maintenance_plan.created", entity_type="maintenance_plan", entity_id=plan.id,
                 changes={"name": plan.name, "equipment_id": equipment.id, "frequency": plan.frequency,
                          "interval_value": plan.interval_value, "next_due_date": plan.next_due_date},
                 ip_address=ip)
    return _read(db, plan)


def update_plan(db: Session, plan_id: uuid.UUID, data: PlanUpdate, ip: str | None) -> PlanRead:
    plan = _load(db, plan_id, for_update=True)
    fields = data.model_fields_set
    if "assigned_membership_id" in fields and data.assigned_membership_id not in (None, plan.assigned_membership_id):
        ensure_executor(db, data.assigned_membership_id)
    changes = {}
    for field in fields:
        value = getattr(data, field)
        if getattr(plan, field) != value:
            changes[field] = {"from": getattr(plan, field), "to": value}
            setattr(plan, field, value)
    schedule_changed = bool(changes.keys() & {"frequency", "interval_value", "start_date"})
    if schedule_changed and "next_due_date" not in fields:
        # Keep the next due date on the new schedule, never earlier than it was.
        plan.next_due_date = recurrence.first_on_or_after(
            plan.frequency, plan.interval_value, plan.start_date, max(plan.next_due_date, plan.start_date))
        changes["next_due_date"] = {"to": plan.next_due_date}
    elif "next_due_date" in fields or schedule_changed:
        _check_due_date(plan.frequency, plan.interval_value, plan.start_date, plan.next_due_date)
    if changes:
        db.flush()
        db.refresh(plan)
        audit.record(db, action="maintenance_plan.updated", entity_type="maintenance_plan", entity_id=plan.id,
                     changes=changes, ip_address=ip)
    return _read(db, plan)


def replace_tasks(db: Session, plan_id: uuid.UUID, tasks: list[PlanTaskInput], ip: str | None) -> PlanRead:
    plan = _load(db, plan_id, for_update=True)
    _replace_tasks(db, plan, tasks)
    audit.record(db, action="maintenance_plan.tasks_replaced", entity_type="maintenance_plan", entity_id=plan.id,
                 changes={"tasks": [t.description for t in tasks]}, ip_address=ip)
    return _read(db, plan)


def set_active(db: Session, plan_id: uuid.UUID, active: bool, ip: str | None) -> PlanRead:
    plan = _load(db, plan_id, for_update=True)
    if plan.is_active == active:
        raise Conflict(f"The plan is already {'active' if active else 'inactive'}.",
                       code=f"maintenance_plan_already_{'active' if active else 'inactive'}")
    if active:
        active_equipment(db, plan.equipment_id)
        # Resume on the schedule: past occurrences of the inactive period are not owed.
        plan.next_due_date = recurrence.first_on_or_after(
            plan.frequency, plan.interval_value, plan.start_date, max(plan.next_due_date, company_today(db)))
    plan.is_active = active
    db.flush()
    db.refresh(plan)
    audit.record(db, action=f"maintenance_plan.{'activated' if active else 'deactivated'}",
                 entity_type="maintenance_plan", entity_id=plan.id,
                 changes={"next_due_date": plan.next_due_date}, ip_address=ip)
    return _read(db, plan)


def delete_plan(db: Session, plan_id: uuid.UUID, ip: str | None) -> None:
    plan = _load(db, plan_id, for_update=True)
    if repo.plan_work_order_counts(db, {plan.id}).get(plan.id):
        raise Conflict("The plan has generated work orders; deactivate it instead.",
                       code="maintenance_plan_in_use")
    audit.record(db, action="maintenance_plan.deleted", entity_type="maintenance_plan", entity_id=plan.id,
                 changes={"name": plan.name}, ip_address=ip)
    db.delete(plan)
    db.flush()


# ------------------------------------------------------------------------ generation


def _generate_one(db: Session, plan: MaintenancePlan, due: date) -> GeneratedWorkOrder:
    existing = db.scalar(text("SELECT id FROM work_orders WHERE plan_id = :p AND plan_due_date = :d"),
                         {"p": plan.id, "d": due})
    work_order_id = existing or db.scalar(text("SELECT app.create_work_order_from_plan(:p, :d)"),
                                          {"p": plan.id, "d": due})
    work_order = db.get(WorkOrder, work_order_id)
    return GeneratedWorkOrder(plan_id=plan.id, due_date=due, work_order_id=work_order_id,
                              reference=work_order.reference, created=existing is None)


def _notify(db: Session, plan: MaintenancePlan, generated: GeneratedWorkOrder, today: date) -> None:
    if generated.created and plan.assigned_membership_id is not None:
        overdue = generated.due_date < today
        people.notify(db, plan.assigned_membership_id,
                      "preventive_maintenance_overdue" if overdue else "preventive_maintenance_due",
                      f"Preventive maintenance {generated.reference} {'overdue' if overdue else 'due'} "
                      f"on {generated.due_date.isoformat()}", plan.name, "work_order", generated.work_order_id)


def _advance(plan: MaintenancePlan, after: date) -> None:
    following = recurrence.first_after(plan.frequency, plan.interval_value, plan.start_date, after)
    plan.next_due_date = max(plan.next_due_date, following)


def generate(db: Session, ctx: TenantContext, plan_id: uuid.UUID, due_date: date | None,
             ip: str | None) -> GenerateResult:
    plan = _load(db, plan_id, for_update=True)
    if not plan.is_active:
        raise PlanInactive()
    active_equipment(db, plan.equipment_id)
    today = company_today(db)
    due = due_date or plan.next_due_date
    if not recurrence.is_occurrence(plan.frequency, plan.interval_value, plan.start_date, due):
        raise NotAnOccurrence()
    if due > today + MAX_AHEAD:
        raise TooFarAhead()
    generated = _generate_one(db, plan, due)
    _advance(plan, due)
    db.flush()
    _notify(db, plan, generated, today)
    audit.record(db, action="maintenance_plan.generated", entity_type="maintenance_plan", entity_id=plan.id,
                 changes={"due_date": due, "work_order_id": generated.work_order_id, "created": generated.created},
                 ip_address=ip)
    return GenerateResult(generated=[generated], skipped_overdue=0, next_due_dates={plan.id: plan.next_due_date})


def generate_due(db: Session, ctx: TenantContext, through: date | None, ip: str | None) -> GenerateResult:
    today = company_today(db)
    through = through or today
    if through > today + MAX_AHEAD:
        raise TooFarAhead()
    generated: list[GeneratedWorkOrder] = []
    skipped = 0
    next_due: dict[uuid.UUID, date] = {}
    for plan in repo.due_plans(db, through):
        overdue = recurrence.between(plan.frequency, plan.interval_value, plan.start_date,
                                     plan.next_due_date, min(through, today - timedelta(days=1)))
        upcoming = recurrence.between(plan.frequency, plan.interval_value, plan.start_date,
                                      max(plan.next_due_date, today), through)
        dates = overdue[-1:] + upcoming[:MAX_PER_PLAN]
        skipped += max(0, len(overdue) - 1)
        for due in dates:
            item = _generate_one(db, plan, due)
            _notify(db, plan, item, today)
            generated.append(item)
        _advance(plan, through)
        next_due[plan.id] = plan.next_due_date
    db.flush()
    if generated or skipped:
        audit.record(db, action="maintenance_plan.generated_due", entity_type="company", entity_id=ctx.company_id,
                     changes={"through": through, "work_orders": [g.reference for g in generated if g.created],
                              "skipped_overdue": skipped}, ip_address=ip)
    return GenerateResult(generated=generated, skipped_overdue=skipped, next_due_dates=next_due)
