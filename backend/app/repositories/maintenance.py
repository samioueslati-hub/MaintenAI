"""Maintenance requests (+ attachments, history) and preventive plans of the current tenant."""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from app.models import (
    Equipment,
    MaintenancePlan,
    MaintenancePlanTask,
    MaintenanceRequest,
    MaintenanceRequestAttachment,
    MaintenanceRequestStatusHistory,
    WorkOrder,
)
from app.repositories.equipment import _like, _locking


def equipment_by_id(db: Session, ids: set[uuid.UUID]) -> dict[uuid.UUID, Equipment]:
    if not ids:
        return {}
    return {e.id: e for e in db.scalars(select(Equipment).where(Equipment.id.in_(ids)))}


# ------------------------------------------------------------------------ requests


def get_request(db: Session, request_id: uuid.UUID, *, for_update: bool = False,
                for_share: bool = False) -> MaintenanceRequest | None:
    query = select(MaintenanceRequest).where(MaintenanceRequest.id == request_id)
    return db.scalar(_locking(query, for_update=for_update, for_share=for_share))


def request_page(db: Session, *, status: str | None, equipment_id: uuid.UUID | None, priority: str | None,
                 requested_by: uuid.UUID | None, search: str | None, limit: int, offset: int
                 ) -> tuple[list[MaintenanceRequest], int]:
    query: Select = select(MaintenanceRequest)
    if status:
        query = query.where(MaintenanceRequest.status == status)
    if equipment_id:
        query = query.where(MaintenanceRequest.equipment_id == equipment_id)
    if priority:
        query = query.where(MaintenanceRequest.priority == priority)
    if requested_by:
        query = query.where(MaintenanceRequest.requested_by_membership_id == requested_by)
    if search:
        pattern = _like(search)
        query = query.where(or_(func.lower(MaintenanceRequest.reference).like(pattern),
                                func.lower(MaintenanceRequest.title).like(pattern)))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(MaintenanceRequest.created_at.desc(), MaintenanceRequest.id)
                      .limit(limit).offset(offset)).all()
    return list(rows), total


def work_order_ids_by_request(db: Session, request_ids: set[uuid.UUID]) -> dict[uuid.UUID, list[uuid.UUID]]:
    result: dict[uuid.UUID, list[uuid.UUID]] = {i: [] for i in request_ids}
    if request_ids:
        for request_id, wo_id in db.execute(
            select(WorkOrder.request_id, WorkOrder.id).where(WorkOrder.request_id.in_(request_ids))
            .order_by(WorkOrder.created_at, WorkOrder.id)
        ):
            result[request_id].append(wo_id)
    return result


def attachment_counts(db: Session, request_ids: set[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not request_ids:
        return {}
    rows = db.execute(
        select(MaintenanceRequestAttachment.request_id, func.count())
        .where(MaintenanceRequestAttachment.request_id.in_(request_ids))
        .group_by(MaintenanceRequestAttachment.request_id)
    ).all()
    return {request_id: int(n) for request_id, n in rows}


def request_history(db: Session, request_id: uuid.UUID) -> list[MaintenanceRequestStatusHistory]:
    return list(db.scalars(
        select(MaintenanceRequestStatusHistory)
        .where(MaintenanceRequestStatusHistory.request_id == request_id)
        .order_by(MaintenanceRequestStatusHistory.changed_at, MaintenanceRequestStatusHistory.id)
    ))


def attachments(db: Session, request_id: uuid.UUID) -> list[MaintenanceRequestAttachment]:
    return list(db.scalars(
        select(MaintenanceRequestAttachment).where(MaintenanceRequestAttachment.request_id == request_id)
        .order_by(MaintenanceRequestAttachment.created_at, MaintenanceRequestAttachment.id)
    ))


def attachment(db: Session, request_id: uuid.UUID, attachment_id: uuid.UUID) -> MaintenanceRequestAttachment | None:
    return db.scalar(select(MaintenanceRequestAttachment).where(
        MaintenanceRequestAttachment.id == attachment_id,
        MaintenanceRequestAttachment.request_id == request_id))


# ------------------------------------------------------------------------ plans


def get_plan(db: Session, plan_id: uuid.UUID, *, for_update: bool = False) -> MaintenancePlan | None:
    query = select(MaintenancePlan).where(MaintenancePlan.id == plan_id)
    return db.scalar(_locking(query, for_update=for_update, for_share=False))


def plan_page(db: Session, *, equipment_id: uuid.UUID | None, is_active: bool | None,
              due_before: date | None, search: str | None, limit: int, offset: int
              ) -> tuple[list[MaintenancePlan], int]:
    query: Select = select(MaintenancePlan)
    if equipment_id:
        query = query.where(MaintenancePlan.equipment_id == equipment_id)
    if is_active is not None:
        query = query.where(MaintenancePlan.is_active.is_(is_active))
    if due_before:
        query = query.where(MaintenancePlan.next_due_date <= due_before)
    if search:
        query = query.where(func.lower(MaintenancePlan.name).like(_like(search)))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(MaintenancePlan.next_due_date, MaintenancePlan.name, MaintenancePlan.id)
                      .limit(limit).offset(offset)).all()
    return list(rows), total


def plan_tasks(db: Session, plan_ids: set[uuid.UUID]) -> dict[uuid.UUID, list[MaintenancePlanTask]]:
    result: dict[uuid.UUID, list[MaintenancePlanTask]] = {i: [] for i in plan_ids}
    if plan_ids:
        for task in db.scalars(select(MaintenancePlanTask).where(MaintenancePlanTask.plan_id.in_(plan_ids))
                               .order_by(MaintenancePlanTask.sequence_number)):
            result[task.plan_id].append(task)
    return result


def plan_work_order_counts(db: Session, plan_ids: set[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not plan_ids:
        return {}
    rows = db.execute(select(WorkOrder.plan_id, func.count()).where(WorkOrder.plan_id.in_(plan_ids))
                      .group_by(WorkOrder.plan_id)).all()
    return {plan_id: int(n) for plan_id, n in rows}


def due_plans(db: Session, through: date) -> list[MaintenancePlan]:
    """Active plans of non-archived equipment due by ``through``, locked for generation."""
    return list(db.scalars(
        select(MaintenancePlan)
        .join(Equipment, Equipment.id == MaintenancePlan.equipment_id)
        .where(MaintenancePlan.is_active.is_(True), MaintenancePlan.next_due_date <= through,
               Equipment.archived_at.is_(None))
        .order_by(MaintenancePlan.next_due_date, MaintenancePlan.id)
        .with_for_update(of=MaintenancePlan)
        .execution_options(populate_existing=True)
    ))
