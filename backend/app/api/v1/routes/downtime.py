"""Equipment downtime events."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.api.deps import ClientInet, TenantDb, require_permission
from app.core.errors import error_responses
from app.db.tenant import TenantContext
from app.schemas.common import Page, PageParams, page_params
from app.schemas.downtime import DowntimeCreate, DowntimeRead, DowntimeUpdate
from app.services import downtime_service

router = APIRouter(prefix="/companies/{company_id}/equipment/{equipment_id}/downtime", tags=["reporting"])

CanView = Annotated[TenantContext, Depends(require_permission("equipment.view"))]
CanManage = Annotated[TenantContext, Depends(require_permission("equipment.view", "work_order.manage"))]


@router.get("", response_model=Page[DowntimeRead], summary="List downtime events",
            description="Newest first. Requires `equipment.view`.", responses=error_responses(401, 403, 404, 422))
def list_downtime(equipment_id: uuid.UUID, db: TenantDb, ctx: CanView,
                  page: Annotated[PageParams, Depends(page_params)]) -> Page[DowntimeRead]:
    return downtime_service.list_events(db, equipment_id, page=page)


@router.post("", status_code=status.HTTP_201_CREATED, response_model=DowntimeRead, summary="Record downtime",
             description="Omit `ended_at` while the equipment is still down. Intervals of one equipment item "
                         "cannot overlap (`409 downtime_overlap`). Requires `work_order.manage`. Audited.",
             responses=error_responses(401, 403, 404, 409, 422))
def record_downtime(equipment_id: uuid.UUID, body: DowntimeCreate, db: TenantDb, ctx: CanManage,
                    ip: ClientInet) -> DowntimeRead:
    return downtime_service.record(db, ctx, equipment_id, body, ip)


@router.patch("/{event_id}", response_model=DowntimeRead, summary="Edit or end a downtime event",
              description="Requires `work_order.manage`. Audited.", responses=error_responses(401, 403, 404, 409, 422))
def update_downtime(equipment_id: uuid.UUID, event_id: uuid.UUID, body: DowntimeUpdate, db: TenantDb,
                    ctx: CanManage, ip: ClientInet) -> DowntimeRead:
    return downtime_service.update(db, equipment_id, event_id, body, ip)
