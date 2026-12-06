"""Roles and the permission catalogue."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import ClientInet, TenantDb, UserDb, require_permission
from app.core.errors import error_responses
from app.db.tenant import TenantContext
from app.schemas.company import PermissionRead, RoleCreate, RoleRead, RoleUpdate
from app.services import role_service

router = APIRouter(prefix="/companies/{company_id}/roles", tags=["roles"])
catalogue_router = APIRouter(prefix="/permissions", tags=["roles"])

CanView = Annotated[TenantContext, Depends(require_permission("user.view"))]
CanManage = Annotated[TenantContext, Depends(require_permission("role.manage"))]

_ESCALATION = ("Requires `role.manage`; you can only use permissions you hold yourself. "
               "System roles are read-only. Audited.")


@catalogue_router.get("", response_model=list[PermissionRead], summary="Permission catalogue",
                      description="All permission codes (global reference data).",
                      responses=error_responses(401))
def list_permissions(db: UserDb) -> list[PermissionRead]:
    return role_service.list_permissions(db)


@router.get("", response_model=list[RoleRead], summary="List roles",
            description="System and custom roles with permissions and member counts. Requires `user.view`.",
            responses=error_responses(401, 403, 422))
def list_roles(db: TenantDb, ctx: CanView) -> list[RoleRead]:
    return role_service.list_roles(db)


@router.get("/{role_id}", response_model=RoleRead, summary="Get a role",
            description="Requires `user.view`.", responses=error_responses(401, 403, 404, 422))
def get_role(role_id: uuid.UUID, db: TenantDb, ctx: CanView) -> RoleRead:
    return role_service.get_role(db, role_id)


@router.post("", status_code=status.HTTP_201_CREATED, response_model=RoleRead,
             summary="Create a custom role", description=_ESCALATION,
             responses=error_responses(401, 403, 409, 422))
def create_role(body: RoleCreate, db: TenantDb, ctx: CanManage, ip: ClientInet) -> RoleRead:
    return role_service.create_role(db, ctx, body, ip)


@router.patch("/{role_id}", response_model=RoleRead, summary="Update a custom role",
              description=_ESCALATION + " Changes apply to all members holding the role on their next request.",
              responses=error_responses(401, 403, 404, 409, 422))
def update_role(role_id: uuid.UUID, body: RoleUpdate, db: TenantDb, ctx: CanManage,
                ip: ClientInet) -> RoleRead:
    return role_service.update_role(db, ctx, role_id, body, ip)


@router.delete("/{role_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete a custom role",
               description=_ESCALATION + " Fails with 409 role_in_use while members or invitations reference it.",
               responses=error_responses(401, 403, 404, 409, 422))
def delete_role(role_id: uuid.UUID, db: TenantDb, ctx: CanManage, ip: ClientInet) -> Response:
    role_service.delete_role(db, ctx, role_id, ip)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
