"""Preventive maintenance plans and work-order generation."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import ClientInet, TenantDb, require_permission
from app.core.errors import error_responses
from app.db.tenant import TenantContext
from app.schemas.common import Page, PageParams, page_params
from app.schemas.maintenance import (
    GenerateDue,
    GenerateRequest,
    GenerateResult,
    PlanCreate,
    PlanRead,
    PlanTasksReplace,
    PlanUpdate,
)
from app.services import plan_service

router = APIRouter(prefix="/companies/{company_id}/maintenance-plans", tags=["preventive maintenance"])

CanView = Annotated[TenantContext, Depends(require_permission("maintenance_plan.view"))]
CanManage = Annotated[TenantContext, Depends(require_permission("maintenance_plan.manage"))]
CanGenerate = Annotated[TenantContext, Depends(require_permission("maintenance_plan.manage", "work_order.create"))]
_MANAGE = "Requires `maintenance_plan.manage`. Audited."
_GENERATE = "Requires `maintenance_plan.manage` and `work_order.create`. Audited."


@router.get("", response_model=Page[PlanRead], summary="List preventive plans",
            description="Ordered by next due date. Requires `maintenance_plan.view`.",
            responses=error_responses(401, 403, 422))
def list_plans(
    db: TenantDb, ctx: CanView, page: Annotated[PageParams, Depends(page_params)],
    equipment_id: Annotated[uuid.UUID | None, Query()] = None,
    is_active: Annotated[bool | None, Query()] = None,
    due_before: Annotated[date | None, Query(description="next_due_date on or before this date.")] = None,
    search: Annotated[str | None, Query(max_length=100)] = None,
) -> Page[PlanRead]:
    return plan_service.list_plans(db, page=page, equipment_id=equipment_id, is_active=is_active,
                                   due_before=due_before, search=search)


@router.post("", status_code=status.HTTP_201_CREATED, response_model=PlanRead, summary="Create a preventive plan",
             description="Calendar recurrence anchored on `start_date`, with an optional checklist and assigned "
                         "technician (who must hold `work_order.execute` or `work_order.manage`). " + _MANAGE,
             responses=error_responses(401, 403, 422))
def create_plan(body: PlanCreate, db: TenantDb, ctx: CanManage, ip: ClientInet) -> PlanRead:
    return plan_service.create_plan(db, body, ip)


@router.post("/generate-due", response_model=GenerateResult, summary="Generate due preventive work orders",
             description="For every active plan due by `through` (default today, company time zone, at most "
                         "31 days ahead). Only the latest missed occurrence of a plan is generated; older ones "
                         "are skipped. Idempotent. " + _GENERATE,
             responses=error_responses(401, 403, 422))
def generate_due(db: TenantDb, ctx: CanGenerate, ip: ClientInet, body: GenerateDue | None = None) -> GenerateResult:
    return plan_service.generate_due(db, ctx, body.through if body else None, ip)


@router.get("/{plan_id}", response_model=PlanRead, summary="Get a preventive plan",
            description="Requires `maintenance_plan.view`.", responses=error_responses(401, 403, 404, 422))
def get_plan(plan_id: uuid.UUID, db: TenantDb, ctx: CanView) -> PlanRead:
    return plan_service.get_plan(db, plan_id)


@router.patch("/{plan_id}", response_model=PlanRead, summary="Edit a preventive plan",
              description="Changing the schedule moves `next_due_date` to the next occurrence of the new "
                          "schedule (never earlier). Generated work orders are not changed. " + _MANAGE,
              responses=error_responses(401, 403, 404, 422))
def update_plan(plan_id: uuid.UUID, body: PlanUpdate, db: TenantDb, ctx: CanManage, ip: ClientInet) -> PlanRead:
    return plan_service.update_plan(db, plan_id, body, ip)


@router.put("/{plan_id}/tasks", response_model=PlanRead, summary="Replace the plan's checklist",
            description="Work orders already generated keep their own copy. " + _MANAGE,
            responses=error_responses(401, 403, 404, 422))
def replace_tasks(plan_id: uuid.UUID, body: PlanTasksReplace, db: TenantDb, ctx: CanManage,
                  ip: ClientInet) -> PlanRead:
    return plan_service.replace_tasks(db, plan_id, body.tasks, ip)


@router.post("/{plan_id}/activate", response_model=PlanRead, summary="Activate a plan",
             description="Resumes at the next occurrence from today. " + _MANAGE,
             responses=error_responses(401, 403, 404, 409, 422))
def activate(plan_id: uuid.UUID, db: TenantDb, ctx: CanManage, ip: ClientInet) -> PlanRead:
    return plan_service.set_active(db, plan_id, True, ip)


@router.post("/{plan_id}/deactivate", response_model=PlanRead, summary="Deactivate a plan",
             description="No more work orders are generated. " + _MANAGE,
             responses=error_responses(401, 403, 404, 409, 422))
def deactivate(plan_id: uuid.UUID, db: TenantDb, ctx: CanManage, ip: ClientInet) -> PlanRead:
    return plan_service.set_active(db, plan_id, False, ip)


@router.delete("/{plan_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete a plan",
               description="Only plans that never generated a work order; otherwise deactivate. " + _MANAGE,
               responses=error_responses(401, 403, 404, 409, 422))
def delete_plan(plan_id: uuid.UUID, db: TenantDb, ctx: CanManage, ip: ClientInet) -> Response:
    plan_service.delete_plan(db, plan_id, ip)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{plan_id}/generate", response_model=GenerateResult, summary="Generate one occurrence",
             description="Creates (or returns) the work order of one occurrence, by default the next due one, "
                         "and advances the plan. " + _GENERATE,
             responses=error_responses(401, 403, 404, 409, 422))
def generate(plan_id: uuid.UUID, db: TenantDb, ctx: CanGenerate, ip: ClientInet,
             body: GenerateRequest | None = None) -> GenerateResult:
    return plan_service.generate(db, ctx, plan_id, body.due_date if body else None, ip)
