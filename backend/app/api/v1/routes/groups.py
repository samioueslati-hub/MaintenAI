"""Departments and equipment categories share one lifecycle; one router factory."""

# No `from __future__ import annotations`: the per-router dependency aliases below are
# local variables, which FastAPI must be able to evaluate eagerly.

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import ClientInet, TenantDb, require_permission
from app.core.errors import error_responses
from app.db.tenant import TenantContext
from app.schemas.equipment import GroupCreate, GroupRead, GroupUpdate, GroupWithCount
from app.services import group_service
from app.services.group_service import CATEGORY, DEPARTMENT, Kind


def build_router(kind: Kind, path: str, label: str, view_permission: str, manage_permission: str) -> APIRouter:
    router = APIRouter(prefix=f"/companies/{{company_id}}/{path}", tags=[path])
    CanView = Annotated[TenantContext, Depends(require_permission(view_permission))]
    CanManage = Annotated[TenantContext, Depends(require_permission(manage_permission))]
    manage_note = f"Requires `{manage_permission}`. Audited."

    @router.get("", response_model=list[GroupWithCount], summary=f"List {label}s",
                description=f"Requires `{view_permission}`. Archived ones only with include_archived.",
                responses=error_responses(401, 403, 422))
    def list_groups(db: TenantDb, ctx: CanView,
                    include_archived: Annotated[bool, Query()] = False) -> list[GroupWithCount]:
        return group_service.list_groups(db, kind, include_archived=include_archived)

    @router.post("", status_code=status.HTTP_201_CREATED, response_model=GroupRead,
                 summary=f"Create a {label}",
                 description=f"Names are unique (case-insensitive) among active {label}s. {manage_note}",
                 responses=error_responses(401, 403, 409, 422))
    def create_group(body: GroupCreate, db: TenantDb, ctx: CanManage, ip: ClientInet) -> GroupRead:
        return group_service.create_group(db, kind, body, ip)

    @router.get("/{group_id}", response_model=GroupRead, summary=f"Get a {label}",
                description=f"Requires `{view_permission}`.", responses=error_responses(401, 403, 404, 422))
    def get_group(group_id: uuid.UUID, db: TenantDb, ctx: CanView) -> GroupRead:
        return group_service.get_group(db, kind, group_id)

    @router.patch("/{group_id}", response_model=GroupRead, summary=f"Rename / describe a {label}",
                  description=f"Archived {label}s must be restored first. {manage_note}",
                  responses=error_responses(401, 403, 404, 409, 422))
    def update_group(group_id: uuid.UUID, body: GroupUpdate, db: TenantDb, ctx: CanManage,
                     ip: ClientInet) -> GroupRead:
        return group_service.update_group(db, kind, group_id, body, ip)

    @router.post("/{group_id}/archive", response_model=GroupRead, summary=f"Archive a {label}",
                 description=f"Refused while active equipment belongs to it. {manage_note}",
                 responses=error_responses(401, 403, 404, 409, 422))
    def archive_group(group_id: uuid.UUID, db: TenantDb, ctx: CanManage, ip: ClientInet) -> GroupRead:
        return group_service.archive_group(db, kind, group_id, ip)

    @router.post("/{group_id}/restore", response_model=GroupRead, summary=f"Restore a {label}",
                 description=f"409 if an active {label} now uses the same name. {manage_note}",
                 responses=error_responses(401, 403, 404, 409, 422))
    def restore_group(group_id: uuid.UUID, db: TenantDb, ctx: CanManage, ip: ClientInet) -> GroupRead:
        return group_service.restore_group(db, kind, group_id, ip)

    return router


departments_router = build_router(DEPARTMENT, "departments", "department", "equipment.view", "department.manage")
categories_router = build_router(CATEGORY, "equipment-categories", "category", "equipment.view", "equipment.manage")
