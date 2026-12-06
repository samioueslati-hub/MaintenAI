"""Work orders: creation, lifecycle, assignments, checklist and comments.

Lifecycle (``TRANSITIONS``)::

    pending/assigned --> in_progress <--> on_hold
            |                 |
            +--> on_hold      +--> completed (summary required)
    any open status --> cancelled (reason required; work_order.manage only)

``pending`` <-> ``assigned`` follows the assignments automatically. Users with
``work_order.manage`` may make any allowed transition; users with ``work_order.execute``
only on work orders assigned to them, and only start / hold / resume / complete. The
database enforces the same rule for UPDATE (RLS policy ``work_orders_update_authorized``);
the checks here give precise errors first. Every status change is written to
``work_order_status_history`` by a trigger, with the actor and the note."""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.core.errors import AppError, Conflict, Forbidden, NotFound
from app.db.tenant import TenantContext
from app.models import (
    MaintenanceRequest,
    WorkOrder,
    WorkOrderAssignment,
    WorkOrderComment,
    WorkOrderTask,
)
from app.repositories import audit, people
from app.repositories import maintenance as mrepo
from app.repositories import work_orders as repo
from app.schemas.common import Page, PageParams
from app.schemas.work_orders import (
    AssignmentRead,
    CommentCreate,
    CommentRead,
    StatusTransition,
    TaskInput,
    TaskRead,
    TaskUpdate,
    WorkOrderCreate,
    WorkOrderDetail,
    WorkOrderRead,
    WorkOrderUpdate,
)
from app.services.maintenance_common import (
    InvalidTransition,
    active_equipment,
    change_status,
    ensure_executor,
    equipment_ref,
    person,
    status_changes,
)

ACTIVE = set(repo.ACTIVE)
TRANSITIONS: dict[str, set[str]] = {
    "pending": {"in_progress", "on_hold", "cancelled"},
    "assigned": {"in_progress", "on_hold", "cancelled"},
    "in_progress": {"on_hold", "completed", "cancelled"},
    "on_hold": {"in_progress", "cancelled"},
}
EXECUTOR_TARGETS = {"in_progress", "on_hold", "completed"}
WORKING = {"in_progress", "on_hold"}


class WorkOrderNotFound(NotFound):
    code = "work_order_not_found"
    detail = "The work order was not found in this company."


class WorkOrderClosed(Conflict):
    code = "work_order_closed"
    detail = "The work order is completed or cancelled and can no longer be changed."


class NotInProgress(Conflict):
    code = "work_order_not_in_progress"
    detail = "Start the work order first (it must be in progress or on hold)."


class NotAssigned(Forbidden):
    code = "work_order_not_assigned"
    detail = "This work order is not assigned to you."


class RequestNotApproved(Conflict):
    code = "request_not_approved"
    detail = "Work orders can only be created from approved (or already converted) requests."


class EquipmentMismatch(AppError):
    status, code = 422, "equipment_mismatch"
    detail = "The work order must concern the request's equipment."


# ------------------------------------------------------------------------ helpers


def load(db: Session, work_order_id: uuid.UUID, *, for_update: bool = False) -> WorkOrder:
    work_order = repo.get(db, work_order_id, for_update=for_update)
    if work_order is None:
        raise WorkOrderNotFound()
    return work_order


def load_open(db: Session, work_order_id: uuid.UUID) -> WorkOrder:
    """Locked FOR UPDATE. RLS applies the UPDATE policy to locking reads, so only managers
    and assigned technicians can lock a work order: callers that technicians reach use
    :func:`load_for_work`, which checks first and reports a precise 403."""
    work_order = load(db, work_order_id, for_update=True)
    if work_order.status not in ACTIVE:
        raise WorkOrderClosed()
    return work_order


def load_for_work(db: Session, ctx: TenantContext, work_order_id: uuid.UUID, *, open_only: bool = True
                  ) -> WorkOrder:
    """Checks that the user may work on the work order, then locks it."""
    require_work_on(db, ctx, load(db, work_order_id))
    return load_open(db, work_order_id) if open_only else load(db, work_order_id, for_update=True)


def can_work_on(db: Session, ctx: TenantContext, work_order: WorkOrder) -> bool:
    """work_order.manage, or work_order.execute and assigned (mirrors the RLS policy)."""
    if ctx.has("work_order.manage"):
        return True
    return ctx.has("work_order.execute") and repo.is_assigned(db, work_order.id, ctx.membership_id)


def require_work_on(db: Session, ctx: TenantContext, work_order: WorkOrder) -> None:
    if can_work_on(db, ctx, work_order):
        return
    if ctx.has("work_order.execute"):
        raise NotAssigned()
    ctx.require("work_order.manage")


def _reads(db: Session, work_orders: list[WorkOrder]) -> list[WorkOrderRead]:
    ids = {w.id for w in work_orders}
    equipment = mrepo.equipment_by_id(db, {w.equipment_id for w in work_orders})
    assignments = repo.assignments(db, ids)
    counts = repo.task_counts(db, ids)
    names = people.names(db, [w.created_by_membership_id for w in work_orders]
                         + [m for a in assignments.values() for x in a
                            for m in (x.membership_id, x.assigned_by_membership_id)])
    now = repo.db_now(db) if work_orders else None
    return [
        WorkOrderRead(
            id=w.id, reference=w.reference, equipment=equipment_ref(equipment[w.equipment_id]),
            request_id=w.request_id, plan_id=w.plan_id, plan_due_date=w.plan_due_date, title=w.title,
            description=w.description, work_type=w.work_type, priority=w.priority, status=w.status,
            due_at=w.due_at, is_overdue=bool(w.due_at and w.status in ACTIVE and w.due_at < now),
            started_at=w.started_at, completed_at=w.completed_at, cancelled_at=w.cancelled_at,
            completion_summary=w.completion_summary, created_by=person(names, w.created_by_membership_id),
            assignees=[AssignmentRead(membership_id=a.membership_id, full_name=names.get(a.membership_id),
                                      assigned_by=person(names, a.assigned_by_membership_id),
                                      assigned_at=a.created_at) for a in assignments[w.id]],
            task_count=counts.get(w.id, (0, 0))[0], tasks_completed=counts.get(w.id, (0, 0))[1],
            created_at=w.created_at, updated_at=w.updated_at,
        )
        for w in work_orders
    ]


def read(db: Session, work_order: WorkOrder) -> WorkOrderRead:
    return _reads(db, [work_order])[0]


def _task_reads(db: Session, tasks: list[WorkOrderTask]) -> list[TaskRead]:
    names = people.names(db, (t.completed_by_membership_id for t in tasks))
    return [TaskRead(id=t.id, sequence_number=t.sequence_number, description=t.description,
                     is_completed=t.is_completed, completed_at=t.completed_at,
                     completed_by=person(names, t.completed_by_membership_id), notes=t.notes,
                     from_plan=t.source_plan_task_id is not None) for t in tasks]


def detail(db: Session, work_order: WorkOrder) -> WorkOrderDetail:
    base = read(db, work_order)
    return WorkOrderDetail(**base.model_dump(), tasks=_task_reads(db, repo.tasks(db, work_order.id)),
                           status_history=status_changes(db, repo.history(db, work_order.id)))


def _notify_assigned(db: Session, ctx: TenantContext, work_order: WorkOrder, membership_id: uuid.UUID) -> None:
    if membership_id != ctx.membership_id:
        people.notify(db, membership_id, "work_order_assigned", f"Work order {work_order.reference} assigned to you",
                      work_order.title, "work_order", work_order.id)


def _assign(db: Session, ctx: TenantContext, work_order: WorkOrder, membership_id: uuid.UUID) -> None:
    ensure_executor(db, membership_id)
    db.add(WorkOrderAssignment(work_order_id=work_order.id, membership_id=membership_id,
                               assigned_by_membership_id=ctx.membership_id))
    db.flush()
    _notify_assigned(db, ctx, work_order, membership_id)


# ------------------------------------------------------------------------ queries


def list_work_orders(db: Session, ctx: TenantContext, *, page: PageParams, status: str | None,
                     equipment_id: uuid.UUID | None, work_type: str | None, priority: str | None,
                     assigned_to: uuid.UUID | None, mine: bool, request_id: uuid.UUID | None,
                     plan_id: uuid.UUID | None, overdue: bool | None, search: str | None) -> Page[WorkOrderRead]:
    rows, total = repo.page(db, status=status, equipment_id=equipment_id, work_type=work_type, priority=priority,
                            assigned_to=ctx.membership_id if mine else assigned_to, request_id=request_id,
                            plan_id=plan_id, overdue=overdue, search=search, limit=page.limit, offset=page.offset)
    return Page[WorkOrderRead](items=_reads(db, rows), total=total, limit=page.limit, offset=page.offset)


def get_work_order(db: Session, work_order_id: uuid.UUID) -> WorkOrderDetail:
    return detail(db, load(db, work_order_id))


# ------------------------------------------------------------------------ creation


def create(db: Session, ctx: TenantContext, data: WorkOrderCreate, ip: str | None, *,
           request: MaintenanceRequest | None = None) -> WorkOrder:
    """Creates a work order. ``request`` (locked by the caller, which also updates its
    status) links it to a request; otherwise ``data.request_id`` is resolved here, must be
    approved or converted, and an approved request becomes converted."""
    convert_request = request is None and data.request_id is not None
    if convert_request:
        request = mrepo.get_request(db, data.request_id, for_update=True)
        if request is None:
            raise NotFound("The maintenance request was not found in this company.",
                           code="maintenance_request_not_found")
        if request.status not in ("approved", "converted"):
            raise RequestNotApproved()
    equipment_id = data.equipment_id
    if request is not None:
        if equipment_id is not None and equipment_id != request.equipment_id:
            raise EquipmentMismatch()
        equipment_id = request.equipment_id
    equipment = active_equipment(db, equipment_id)
    assignees = list(dict.fromkeys(data.assignee_membership_ids))
    if assignees:
        ctx.require("work_order.assign")

    work_order = WorkOrder(
        equipment_id=equipment.id, request_id=request.id if request else None,
        created_by_membership_id=ctx.membership_id, title=data.title, description=data.description,
        work_type=data.work_type, priority=data.priority, due_at=data.due_at,
        status="assigned" if assignees else "pending",
    )
    db.add(work_order)
    db.flush()
    db.refresh(work_order)
    for number, task in enumerate(data.tasks, start=1):
        db.add(WorkOrderTask(work_order_id=work_order.id, description=task.description, sequence_number=number))
    for membership_id in assignees:
        _assign(db, ctx, work_order, membership_id)
    if convert_request and request.status == "approved":
        change_status(db, request, "converted", f"Work order {work_order.reference}")
    audit.record(db, action="work_order.created", entity_type="work_order", entity_id=work_order.id,
                 changes={"reference": work_order.reference, "equipment_id": equipment.id,
                          "request_id": work_order.request_id, "work_type": work_order.work_type,
                          "assignees": assignees}, ip_address=ip)
    return work_order


def create_work_order(db: Session, ctx: TenantContext, data: WorkOrderCreate, ip: str | None) -> WorkOrderDetail:
    return detail(db, create(db, ctx, data, ip))


def update_work_order(db: Session, ctx: TenantContext, work_order_id: uuid.UUID, data: WorkOrderUpdate,
                      ip: str | None) -> WorkOrderDetail:
    work_order = load_open(db, work_order_id)
    changes = {}
    for field in data.model_fields_set:
        value = getattr(data, field)
        if getattr(work_order, field) != value:
            changes[field] = {"from": getattr(work_order, field), "to": value}
            setattr(work_order, field, value)
    if changes:
        db.flush()
        db.refresh(work_order)
        audit.record(db, action="work_order.updated", entity_type="work_order", entity_id=work_order.id,
                     changes=changes, ip_address=ip)
    return detail(db, work_order)


# ------------------------------------------------------------------------ lifecycle


def transition(db: Session, ctx: TenantContext, work_order_id: uuid.UUID, data: StatusTransition,
               ip: str | None) -> WorkOrderDetail:
    work_order = load_for_work(db, ctx, work_order_id, open_only=False)
    current, target = work_order.status, data.status
    if target not in TRANSITIONS.get(current, set()):
        raise InvalidTransition("work order", current, target)
    if not ctx.has("work_order.manage") and target not in EXECUTOR_TARGETS:
        raise Forbidden("Only users with work_order.manage can cancel a work order.", code="permission_denied")

    now = repo.db_now(db)
    if target == "in_progress" and work_order.started_at is None:
        work_order.started_at = now
    elif target == "completed":
        work_order.completed_at = now
        work_order.completion_summary = data.completion_summary
    elif target == "cancelled":
        work_order.cancelled_at = now
    change_status(db, work_order, target, data.note)
    db.refresh(work_order)

    if target == "completed":
        recipients = {work_order.created_by_membership_id}
        if work_order.request_id:
            request = mrepo.get_request(db, work_order.request_id)
            recipients.add(request.requested_by_membership_id if request else None)
        for membership_id in recipients - {None, ctx.membership_id}:
            people.notify(db, membership_id, "work_order_completed", f"Work order {work_order.reference} completed",
                          work_order.title, "work_order", work_order.id)
    audit.record(db, action=f"work_order.{target}", entity_type="work_order", entity_id=work_order.id,
                 changes={"from": current, "to": target, "note": data.note}, ip_address=ip)
    return detail(db, work_order)


# ------------------------------------------------------------------------ assignments


def add_assignment(db: Session, ctx: TenantContext, work_order_id: uuid.UUID, membership_id: uuid.UUID,
                   ip: str | None) -> WorkOrderDetail:
    work_order = load_open(db, work_order_id)
    if repo.is_assigned(db, work_order.id, membership_id):
        raise Conflict("The member is already assigned to this work order.", code="already_assigned")
    _assign(db, ctx, work_order, membership_id)
    if work_order.status == "pending":
        change_status(db, work_order, "assigned", None)
    audit.record(db, action="work_order.assigned", entity_type="work_order", entity_id=work_order.id,
                 changes={"membership_id": membership_id}, ip_address=ip)
    return detail(db, work_order)


def remove_assignment(db: Session, ctx: TenantContext, work_order_id: uuid.UUID, membership_id: uuid.UUID,
                      ip: str | None) -> WorkOrderDetail:
    work_order = load_open(db, work_order_id)
    assignment = repo.assignment(db, work_order.id, membership_id)
    if assignment is None:
        raise NotFound("The member is not assigned to this work order.", code="assignment_not_found")
    db.delete(assignment)
    db.flush()
    if work_order.status == "assigned" and not repo.assignments(db, {work_order.id})[work_order.id]:
        change_status(db, work_order, "pending", None)
    audit.record(db, action="work_order.unassigned", entity_type="work_order", entity_id=work_order.id,
                 changes={"membership_id": membership_id}, ip_address=ip)
    return detail(db, work_order)


# ------------------------------------------------------------------------ checklist


def list_tasks(db: Session, work_order_id: uuid.UUID) -> list[TaskRead]:
    load(db, work_order_id)
    return _task_reads(db, repo.tasks(db, work_order_id))


def add_task(db: Session, work_order_id: uuid.UUID, data: TaskInput, ip: str | None) -> TaskRead:
    work_order = load_open(db, work_order_id)
    task = WorkOrderTask(work_order_id=work_order.id, description=data.description,
                         sequence_number=repo.next_task_number(db, work_order.id))
    db.add(task)
    db.flush()
    db.refresh(task)
    audit.record(db, action="work_order.task_added", entity_type="work_order", entity_id=work_order.id,
                 changes={"task_id": task.id, "description": task.description}, ip_address=ip)
    return _task_reads(db, [task])[0]


def _task(db: Session, work_order_id: uuid.UUID, task_id: uuid.UUID) -> WorkOrderTask:
    task = repo.task(db, work_order_id, task_id)
    if task is None:
        raise NotFound("The checklist item was not found.", code="task_not_found")
    return task


def update_task(db: Session, ctx: TenantContext, work_order_id: uuid.UUID, task_id: uuid.UUID,
                data: TaskUpdate, ip: str | None) -> TaskRead:
    fields = data.model_fields_set
    if "description" in fields:
        ctx.require("work_order.manage")
    work_order = load_for_work(db, ctx, work_order_id)
    task = _task(db, work_order.id, task_id)
    changes = {}
    if fields & {"is_completed", "notes"} and work_order.status not in WORKING:
        raise NotInProgress()
    if "description" in fields and data.description != task.description:
        changes["description"] = {"from": task.description, "to": data.description}
        task.description = data.description
    if "notes" in fields and data.notes != task.notes:
        changes["notes"] = {"from": task.notes, "to": data.notes}
        task.notes = data.notes
    if "is_completed" in fields and data.is_completed != task.is_completed:
        changes["is_completed"] = data.is_completed
        task.is_completed = data.is_completed
        task.completed_at = repo.db_now(db) if data.is_completed else None
        task.completed_by_membership_id = ctx.membership_id if data.is_completed else None
    if changes:
        db.flush()
        db.refresh(task)
        audit.record(db, action="work_order.task_updated", entity_type="work_order", entity_id=work_order.id,
                     changes={"task_id": task.id, **changes}, ip_address=ip)
    return _task_reads(db, [task])[0]


def delete_task(db: Session, work_order_id: uuid.UUID, task_id: uuid.UUID, ip: str | None) -> None:
    work_order = load_open(db, work_order_id)
    task = _task(db, work_order.id, task_id)
    audit.record(db, action="work_order.task_deleted", entity_type="work_order", entity_id=work_order.id,
                 changes={"task_id": task.id, "description": task.description}, ip_address=ip)
    db.delete(task)
    db.flush()


# ------------------------------------------------------------------------ comments


def _comment_reads(db: Session, comments: list[WorkOrderComment]) -> list[CommentRead]:
    names = people.names(db, (c.author_membership_id for c in comments))
    return [CommentRead(id=c.id, author=person(names, c.author_membership_id), body=c.body,
                        created_at=c.created_at, updated_at=c.updated_at) for c in comments]


def list_comments(db: Session, work_order_id: uuid.UUID) -> list[CommentRead]:
    load(db, work_order_id)
    return _comment_reads(db, repo.comments(db, work_order_id))


def add_comment(db: Session, ctx: TenantContext, work_order_id: uuid.UUID, data: CommentCreate) -> CommentRead:
    work_order = load(db, work_order_id)
    if not (ctx.has("work_order.create") or can_work_on(db, ctx, work_order)):
        require_work_on(db, ctx, work_order)
    comment = WorkOrderComment(work_order_id=work_order.id, author_membership_id=ctx.membership_id, body=data.body)
    db.add(comment)
    db.flush()
    db.refresh(comment)
    return _comment_reads(db, [comment])[0]


def update_comment(db: Session, ctx: TenantContext, work_order_id: uuid.UUID, comment_id: uuid.UUID,
                   data: CommentCreate) -> CommentRead:
    load(db, work_order_id)
    comment = repo.comment(db, work_order_id, comment_id)
    if comment is None:
        raise NotFound("The comment was not found.", code="comment_not_found")
    if comment.author_membership_id != ctx.membership_id:
        raise Forbidden("Only the author can edit a comment.", code="not_comment_author")
    comment.body = data.body
    db.flush()
    db.refresh(comment)
    return _comment_reads(db, [comment])[0]
