"""Work orders: lifecycle, technician assignments, checklist, comments, interventions."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import ClientInet, TenantDb, require_permission
from app.core.errors import error_responses
from app.db.tenant import TenantContext
from app.schemas.common import Page, PageParams, page_params
from app.schemas.inventory import PartUseCreate, PartUseRead
from app.schemas.maintenance import Priority
from app.schemas.work_orders import (
    AssignmentCreate,
    CommentCreate,
    CommentRead,
    InterventionCreate,
    InterventionRead,
    InterventionUpdate,
    StatusTransition,
    TaskInput,
    TaskRead,
    TaskUpdate,
    WorkOrderCreate,
    WorkOrderDetail,
    WorkOrderRead,
    WorkOrderStatus,
    WorkOrderUpdate,
    WorkType,
)
from app.services import intervention_service, inventory_service, work_order_service

router = APIRouter(prefix="/companies/{company_id}/work-orders", tags=["work orders"])

CanView = Annotated[TenantContext, Depends(require_permission("work_order.view"))]
CanCreate = Annotated[TenantContext, Depends(require_permission("work_order.create"))]
CanManage = Annotated[TenantContext, Depends(require_permission("work_order.manage"))]
CanAssign = Annotated[TenantContext, Depends(require_permission("work_order.assign"))]
CanRecord = Annotated[TenantContext, Depends(require_permission("work_order.view", "intervention.record"))]
_WORKER = ("`work_order.manage`, or `work_order.execute` on a work order assigned to you "
           "(the database enforces the same rule).")


@router.get("", response_model=Page[WorkOrderRead], summary="List work orders",
            description="Newest first. `mine=true`: assigned to you. `overdue=true`: open and past `due_at`. "
                        "Requires `work_order.view`.",
            responses=error_responses(401, 403, 422))
def list_work_orders(
    db: TenantDb, ctx: CanView, page: Annotated[PageParams, Depends(page_params)],
    status_: Annotated[WorkOrderStatus | None, Query(alias="status")] = None,
    equipment_id: Annotated[uuid.UUID | None, Query()] = None,
    work_type: Annotated[WorkType | None, Query()] = None,
    priority: Annotated[Priority | None, Query()] = None,
    assigned_to: Annotated[uuid.UUID | None, Query(description="Membership id.")] = None,
    mine: Annotated[bool, Query()] = False,
    request_id: Annotated[uuid.UUID | None, Query()] = None,
    plan_id: Annotated[uuid.UUID | None, Query()] = None,
    overdue: Annotated[bool | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=100, description="Reference or title.")] = None,
) -> Page[WorkOrderRead]:
    return work_order_service.list_work_orders(
        db, ctx, page=page, status=status_, equipment_id=equipment_id, work_type=work_type, priority=priority,
        assigned_to=assigned_to, mine=mine, request_id=request_id, plan_id=plan_id, overdue=overdue,
        search=search)


@router.post("", status_code=status.HTTP_201_CREATED, response_model=WorkOrderDetail, summary="Create a work order",
             description="For active equipment, optionally from an approved or converted request (an approved "
                         "request becomes `converted`). Assigning technicians requires `work_order.assign`. "
                         "Requires `work_order.create`. Audited.",
             responses=error_responses(401, 403, 404, 409, 422))
def create_work_order(body: WorkOrderCreate, db: TenantDb, ctx: CanCreate, ip: ClientInet) -> WorkOrderDetail:
    return work_order_service.create_work_order(db, ctx, body, ip)


@router.get("/{work_order_id}", response_model=WorkOrderDetail, summary="Get a work order",
            description="Includes assignees, checklist and status history. Requires `work_order.view`.",
            responses=error_responses(401, 403, 404, 422))
def get_work_order(work_order_id: uuid.UUID, db: TenantDb, ctx: CanView) -> WorkOrderDetail:
    return work_order_service.get_work_order(db, work_order_id)


@router.patch("/{work_order_id}", response_model=WorkOrderDetail, summary="Edit a work order",
              description="Title, description, priority, due date of an open work order. "
                          "Requires `work_order.manage`. Audited.",
              responses=error_responses(401, 403, 404, 409, 422))
def update_work_order(work_order_id: uuid.UUID, body: WorkOrderUpdate, db: TenantDb, ctx: CanManage,
                      ip: ClientInet) -> WorkOrderDetail:
    return work_order_service.update_work_order(db, ctx, work_order_id, body, ip)


@router.post("/{work_order_id}/status", response_model=WorkOrderDetail, summary="Change the status",
             description="Start (`in_progress`), hold, resume, complete (summary required) or cancel (reason "
                         "required; `work_order.manage` only). Allowed for " + _WORKER + " Recorded in the "
                         "status history; audited.",
             responses=error_responses(401, 403, 404, 409, 422))
def change_status(work_order_id: uuid.UUID, body: StatusTransition, db: TenantDb, ctx: CanView,
                  ip: ClientInet) -> WorkOrderDetail:
    return work_order_service.transition(db, ctx, work_order_id, body, ip)


# ------------------------------------------------------------------------ assignments


@router.post("/{work_order_id}/assignments", response_model=WorkOrderDetail, summary="Assign a technician",
             description="The member must be active and hold `work_order.execute` or `work_order.manage`; "
                         "they are notified. A `pending` work order becomes `assigned`. "
                         "Requires `work_order.assign`. Audited.",
             responses=error_responses(401, 403, 404, 409, 422))
def assign(work_order_id: uuid.UUID, body: AssignmentCreate, db: TenantDb, ctx: CanAssign,
           ip: ClientInet) -> WorkOrderDetail:
    return work_order_service.add_assignment(db, ctx, work_order_id, body.membership_id, ip)


@router.delete("/{work_order_id}/assignments/{membership_id}", response_model=WorkOrderDetail,
               summary="Unassign a technician",
               description="An `assigned` work order without assignees returns to `pending`. "
                           "Requires `work_order.assign`. Audited.",
               responses=error_responses(401, 403, 404, 409, 422))
def unassign(work_order_id: uuid.UUID, membership_id: uuid.UUID, db: TenantDb, ctx: CanAssign,
             ip: ClientInet) -> WorkOrderDetail:
    return work_order_service.remove_assignment(db, ctx, work_order_id, membership_id, ip)


# ------------------------------------------------------------------------ checklist


@router.get("/{work_order_id}/tasks", response_model=list[TaskRead], summary="List checklist items",
            description="Requires `work_order.view`.", responses=error_responses(401, 403, 404, 422))
def list_tasks(work_order_id: uuid.UUID, db: TenantDb, ctx: CanView) -> list[TaskRead]:
    return work_order_service.list_tasks(db, work_order_id)


@router.post("/{work_order_id}/tasks", status_code=status.HTTP_201_CREATED, response_model=TaskRead,
             summary="Add a checklist item", description="Requires `work_order.manage`. Audited.",
             responses=error_responses(401, 403, 404, 409, 422))
def add_task(work_order_id: uuid.UUID, body: TaskInput, db: TenantDb, ctx: CanManage, ip: ClientInet) -> TaskRead:
    return work_order_service.add_task(db, work_order_id, body, ip)


@router.patch("/{work_order_id}/tasks/{task_id}", response_model=TaskRead, summary="Update a checklist item",
              description="Tick / untick and notes (work order in progress or on hold): " + _WORKER
                          + " Description: `work_order.manage`. Audited.",
              responses=error_responses(401, 403, 404, 409, 422))
def update_task(work_order_id: uuid.UUID, task_id: uuid.UUID, body: TaskUpdate, db: TenantDb, ctx: CanView,
                ip: ClientInet) -> TaskRead:
    return work_order_service.update_task(db, ctx, work_order_id, task_id, body, ip)


@router.delete("/{work_order_id}/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT,
               summary="Remove a checklist item", description="Requires `work_order.manage`. Audited.",
               responses=error_responses(401, 403, 404, 409, 422))
def delete_task(work_order_id: uuid.UUID, task_id: uuid.UUID, db: TenantDb, ctx: CanManage,
                ip: ClientInet) -> Response:
    work_order_service.delete_task(db, work_order_id, task_id, ip)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------------ comments


@router.get("/{work_order_id}/comments", response_model=list[CommentRead], summary="List comments",
            description="Requires `work_order.view`.", responses=error_responses(401, 403, 404, 422))
def list_comments(work_order_id: uuid.UUID, db: TenantDb, ctx: CanView) -> list[CommentRead]:
    return work_order_service.list_comments(db, work_order_id)


@router.post("/{work_order_id}/comments", status_code=status.HTTP_201_CREATED, response_model=CommentRead,
             summary="Add a comment",
             description="`work_order.create`, or " + _WORKER, responses=error_responses(401, 403, 404, 422))
def add_comment(work_order_id: uuid.UUID, body: CommentCreate, db: TenantDb, ctx: CanView) -> CommentRead:
    return work_order_service.add_comment(db, ctx, work_order_id, body)


@router.patch("/{work_order_id}/comments/{comment_id}", response_model=CommentRead, summary="Edit your comment",
              description="Only the author.", responses=error_responses(401, 403, 404, 422))
def update_comment(work_order_id: uuid.UUID, comment_id: uuid.UUID, body: CommentCreate, db: TenantDb,
                   ctx: CanView) -> CommentRead:
    return work_order_service.update_comment(db, ctx, work_order_id, comment_id, body)


# ------------------------------------------------------------------------ interventions


@router.get("/{work_order_id}/interventions", response_model=list[InterventionRead], summary="List interventions",
            description="Requires `work_order.view`.", responses=error_responses(401, 403, 404, 422))
def list_interventions(work_order_id: uuid.UUID, db: TenantDb, ctx: CanView) -> list[InterventionRead]:
    return intervention_service.list_interventions(db, work_order_id)


@router.post("/{work_order_id}/interventions", status_code=status.HTTP_201_CREATED,
             response_model=InterventionRead, summary="Record an intervention",
             description="Work performed, symptoms, root cause, labour time and costs, on a work order in "
                         "progress or on hold. Requires `intervention.record` and " + _WORKER
                         + " Recording for another technician requires `work_order.manage`. Audited.",
             responses=error_responses(401, 403, 404, 409, 422))
def record_intervention(work_order_id: uuid.UUID, body: InterventionCreate, db: TenantDb, ctx: CanRecord,
                        ip: ClientInet) -> InterventionRead:
    return intervention_service.record(db, ctx, work_order_id, body, ip)


@router.patch("/{work_order_id}/interventions/{intervention_id}", response_model=InterventionRead,
              summary="Correct an intervention",
              description="Its author or `work_order.manage`, while the work order is open. Requires "
                          "`intervention.record`. Audited.",
              responses=error_responses(401, 403, 404, 409, 422))
def update_intervention(work_order_id: uuid.UUID, intervention_id: uuid.UUID, body: InterventionUpdate,
                        db: TenantDb, ctx: CanRecord, ip: ClientInet) -> InterventionRead:
    return intervention_service.update(db, ctx, work_order_id, intervention_id, body, ip)


@router.get("/{work_order_id}/interventions/{intervention_id}/parts", response_model=list[PartUseRead],
            summary="Parts used in an intervention", description="Requires `work_order.view`.",
            responses=error_responses(401, 403, 404, 422))
def list_parts_used(work_order_id: uuid.UUID, intervention_id: uuid.UUID, db: TenantDb,
                    ctx: CanView) -> list[PartUseRead]:
    return inventory_service.list_parts_used(db, work_order_id, intervention_id)


@router.post("/{work_order_id}/interventions/{intervention_id}/parts", status_code=status.HTTP_201_CREATED,
             response_model=PartUseRead, summary="Use a spare part",
             description="Consumes stock (a `consumption` ledger entry linked to the work order, written by the "
                         "database) at the part's current unit cost. The work order must be in progress or on "
                         "hold. Corrections are made with returns, never by editing history. Requires "
                         "`intervention.record` and " + _WORKER + " Audited.",
             responses=error_responses(401, 403, 404, 409, 422))
def use_part(work_order_id: uuid.UUID, intervention_id: uuid.UUID, body: PartUseCreate, db: TenantDb,
             ctx: CanRecord, ip: ClientInet) -> PartUseRead:
    return inventory_service.use_part(db, ctx, work_order_id, intervention_id, body, ip)
