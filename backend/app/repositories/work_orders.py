"""Work orders and their children (assignments, checklist, comments, interventions)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import Select, func, or_, select, text
from sqlalchemy.orm import Session

from app.models import (
    Intervention,
    InterventionPart,
    MaintenanceRequest,
    WorkOrder,
    WorkOrderAssignment,
    WorkOrderComment,
    WorkOrderStatusHistory,
    WorkOrderTask,
)
from app.repositories.equipment import _like, _locking

ACTIVE = ("pending", "assigned", "in_progress", "on_hold")


def get(db: Session, work_order_id: uuid.UUID, *, for_update: bool = False) -> WorkOrder | None:
    query = select(WorkOrder).where(WorkOrder.id == work_order_id)
    return db.scalar(_locking(query, for_update=for_update, for_share=False))


def page(db: Session, *, status: str | None, equipment_id: uuid.UUID | None, work_type: str | None,
         priority: str | None, assigned_to: uuid.UUID | None, request_id: uuid.UUID | None,
         plan_id: uuid.UUID | None, overdue: bool | None, search: str | None, limit: int, offset: int
         ) -> tuple[list[WorkOrder], int]:
    query: Select = select(WorkOrder)
    if status:
        query = query.where(WorkOrder.status == status)
    if equipment_id:
        query = query.where(WorkOrder.equipment_id == equipment_id)
    if work_type:
        query = query.where(WorkOrder.work_type == work_type)
    if priority:
        query = query.where(WorkOrder.priority == priority)
    if assigned_to:
        query = query.where(select(WorkOrderAssignment.id).where(
            WorkOrderAssignment.work_order_id == WorkOrder.id,
            WorkOrderAssignment.membership_id == assigned_to).exists())
    if request_id:
        query = query.where(WorkOrder.request_id == request_id)
    if plan_id:
        query = query.where(WorkOrder.plan_id == plan_id)
    if overdue is not None:
        condition = WorkOrder.status.in_(ACTIVE) & (WorkOrder.due_at < func.now())
        query = query.where(condition if overdue else ~condition | WorkOrder.due_at.is_(None))
    if search:
        pattern = _like(search)
        query = query.where(or_(func.lower(WorkOrder.reference).like(pattern),
                                func.lower(WorkOrder.title).like(pattern)))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(WorkOrder.created_at.desc(), WorkOrder.id).limit(limit).offset(offset)).all()
    return list(rows), total


def assignments(db: Session, work_order_ids: set[uuid.UUID]) -> dict[uuid.UUID, list[WorkOrderAssignment]]:
    result: dict[uuid.UUID, list[WorkOrderAssignment]] = {i: [] for i in work_order_ids}
    if work_order_ids:
        for a in db.scalars(select(WorkOrderAssignment).where(WorkOrderAssignment.work_order_id.in_(work_order_ids))
                            .order_by(WorkOrderAssignment.created_at, WorkOrderAssignment.id)):
            result[a.work_order_id].append(a)
    return result


def assignment(db: Session, work_order_id: uuid.UUID, membership_id: uuid.UUID) -> WorkOrderAssignment | None:
    return db.scalar(select(WorkOrderAssignment).where(WorkOrderAssignment.work_order_id == work_order_id,
                                                       WorkOrderAssignment.membership_id == membership_id))


def is_assigned(db: Session, work_order_id: uuid.UUID, membership_id: uuid.UUID) -> bool:
    return assignment(db, work_order_id, membership_id) is not None


def task_counts(db: Session, work_order_ids: set[uuid.UUID]) -> dict[uuid.UUID, tuple[int, int]]:
    if not work_order_ids:
        return {}
    rows = db.execute(
        select(WorkOrderTask.work_order_id, func.count(), func.count().filter(WorkOrderTask.is_completed))
        .where(WorkOrderTask.work_order_id.in_(work_order_ids)).group_by(WorkOrderTask.work_order_id)
    ).all()
    return {wo: (int(total), int(done)) for wo, total, done in rows}


def tasks(db: Session, work_order_id: uuid.UUID) -> list[WorkOrderTask]:
    return list(db.scalars(select(WorkOrderTask).where(WorkOrderTask.work_order_id == work_order_id)
                           .order_by(WorkOrderTask.sequence_number)))


def task(db: Session, work_order_id: uuid.UUID, task_id: uuid.UUID) -> WorkOrderTask | None:
    return db.scalar(select(WorkOrderTask).where(WorkOrderTask.id == task_id,
                                                 WorkOrderTask.work_order_id == work_order_id))


def next_task_number(db: Session, work_order_id: uuid.UUID) -> int:
    current = db.scalar(select(func.max(WorkOrderTask.sequence_number))
                        .where(WorkOrderTask.work_order_id == work_order_id))
    return (current or 0) + 1


def history(db: Session, work_order_id: uuid.UUID) -> list[WorkOrderStatusHistory]:
    return list(db.scalars(select(WorkOrderStatusHistory).where(WorkOrderStatusHistory.work_order_id == work_order_id)
                           .order_by(WorkOrderStatusHistory.changed_at, WorkOrderStatusHistory.id)))


def comments(db: Session, work_order_id: uuid.UUID) -> list[WorkOrderComment]:
    return list(db.scalars(select(WorkOrderComment).where(WorkOrderComment.work_order_id == work_order_id)
                           .order_by(WorkOrderComment.created_at, WorkOrderComment.id)))


def comment(db: Session, work_order_id: uuid.UUID, comment_id: uuid.UUID) -> WorkOrderComment | None:
    return db.scalar(select(WorkOrderComment).where(WorkOrderComment.id == comment_id,
                                                    WorkOrderComment.work_order_id == work_order_id))


def interventions(db: Session, work_order_id: uuid.UUID) -> list[Intervention]:
    return list(db.scalars(select(Intervention).where(Intervention.work_order_id == work_order_id)
                           .order_by(Intervention.started_at, Intervention.id)))


def intervention(db: Session, work_order_id: uuid.UUID, intervention_id: uuid.UUID,
                 *, for_update: bool = False) -> Intervention | None:
    query = select(Intervention).where(Intervention.id == intervention_id,
                                       Intervention.work_order_id == work_order_id)
    return db.scalar(_locking(query, for_update=for_update, for_share=False))


def parts_costs(db: Session, intervention_ids: set[uuid.UUID]) -> dict[uuid.UUID, Decimal]:
    if not intervention_ids:
        return {}
    rows = db.execute(
        select(InterventionPart.intervention_id,
               func.sum(InterventionPart.quantity_used * InterventionPart.unit_cost_snapshot))
        .where(InterventionPart.intervention_id.in_(intervention_ids))
        .group_by(InterventionPart.intervention_id)
    ).all()
    return {i: Decimal(total or 0) for i, total in rows}


def request_references(db: Session, request_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not request_ids:
        return {}
    return dict(db.execute(select(MaintenanceRequest.id, MaintenanceRequest.reference)
                           .where(MaintenanceRequest.id.in_(request_ids))).tuples().all())


def db_now(db: Session) -> datetime:
    """Transaction timestamp (the same ``now()`` the database uses)."""
    value = db.scalar(text("SELECT now()"))
    return value if value.tzinfo else value.replace(tzinfo=UTC)


# ------------------------------------------------------------------------ equipment history


_HISTORY_SQL = text("""
    WITH wo AS (
        SELECT w.* FROM work_orders w WHERE w.equipment_id = :equipment_id
    ), iv AS (
        SELECT i.work_order_id,
               count(*) AS interventions,
               coalesce(sum(i.labor_minutes), 0) AS labor_minutes,
               coalesce(sum(i.labor_cost), 0) AS labor_cost,
               coalesce(sum(i.other_cost), 0) AS other_cost,
               coalesce(sum(p.parts_cost), 0) AS parts_cost,
               array_agg(DISTINCT i.performed_by_membership_id) AS technicians
        FROM interventions i
        JOIN wo ON wo.id = i.work_order_id
        LEFT JOIN (
            SELECT ip.intervention_id, sum(ip.quantity_used * ip.unit_cost_snapshot) AS parts_cost
            FROM intervention_parts ip GROUP BY ip.intervention_id
        ) p ON p.intervention_id = i.id
        GROUP BY i.work_order_id
    )
    SELECT wo.id, wo.reference, wo.title, wo.work_type, wo.status, r.reference AS request_reference,
           wo.plan_id, wo.created_at, wo.started_at, wo.completed_at, wo.completion_summary,
           coalesce(iv.interventions, 0) AS interventions,
           coalesce(iv.labor_minutes, 0) AS labor_minutes,
           coalesce(iv.labor_cost, 0) AS labor_cost,
           coalesce(iv.other_cost, 0) AS other_cost,
           coalesce(iv.parts_cost, 0) AS parts_cost,
           coalesce(iv.technicians, ARRAY[]::uuid[]) AS technicians,
           count(*) OVER () AS total_rows
    FROM wo
    LEFT JOIN iv ON iv.work_order_id = wo.id
    LEFT JOIN maintenance_requests r ON r.id = wo.request_id
    ORDER BY coalesce(wo.completed_at, wo.created_at) DESC, wo.id
    LIMIT :limit OFFSET :offset
""")

_HISTORY_TOTALS_SQL = text("""
    SELECT count(*) AS work_orders,
           count(*) FILTER (WHERE w.status = 'completed') AS completed,
           count(*) FILTER (WHERE w.work_type = 'corrective') AS corrective,
           count(*) FILTER (WHERE w.work_type = 'preventive') AS preventive,
           (SELECT count(*) FROM interventions i JOIN work_orders x ON x.id = i.work_order_id
             WHERE x.equipment_id = :equipment_id) AS interventions,
           (SELECT coalesce(sum(i.labor_minutes), 0) FROM interventions i JOIN work_orders x
             ON x.id = i.work_order_id WHERE x.equipment_id = :equipment_id) AS labor_minutes,
           (SELECT coalesce(sum(i.labor_cost), 0) FROM interventions i JOIN work_orders x
             ON x.id = i.work_order_id WHERE x.equipment_id = :equipment_id) AS labor_cost,
           (SELECT coalesce(sum(i.other_cost), 0) FROM interventions i JOIN work_orders x
             ON x.id = i.work_order_id WHERE x.equipment_id = :equipment_id) AS other_cost,
           (SELECT coalesce(sum(ip.quantity_used * ip.unit_cost_snapshot), 0) FROM intervention_parts ip
             JOIN interventions i ON i.id = ip.intervention_id JOIN work_orders x ON x.id = i.work_order_id
             WHERE x.equipment_id = :equipment_id) AS parts_cost
    FROM work_orders w WHERE w.equipment_id = :equipment_id
""")


def equipment_history(db: Session, equipment_id: uuid.UUID, *, limit: int, offset: int):
    """Rows (RLS-scoped like everything else) and totals over all work orders."""
    rows = db.execute(_HISTORY_SQL, {"equipment_id": equipment_id, "limit": limit, "offset": offset}).mappings().all()
    totals = db.execute(_HISTORY_TOTALS_SQL, {"equipment_id": equipment_id}).mappings().one()
    return rows, totals
