"""Company members."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query

from app.api.deps import ClientInet, TenantDb, require_permission
from app.core.errors import error_responses
from app.db.tenant import TenantContext
from app.schemas.common import Page, PageParams, page_params
from app.schemas.company import MemberRead, MemberUpdate
from app.services import member_service

router = APIRouter(prefix="/companies/{company_id}/members", tags=["members"])

CanView = Annotated[TenantContext, Depends(require_permission("user.view"))]
CanManage = Annotated[TenantContext, Depends(require_permission("user.manage"))]


@router.get("", response_model=Page[MemberRead], summary="List members",
            description="Members of the company with their role. Requires `user.view`.",
            responses=error_responses(401, 403, 422))
def list_members(
    db: TenantDb, ctx: CanView, page: Annotated[PageParams, Depends(page_params)],
    status: Annotated[Literal["active", "disabled"] | None, Query()] = None,
    role_id: Annotated[uuid.UUID | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=100, description="Name or e-mail contains.")] = None,
) -> Page[MemberRead]:
    return member_service.list_members(db, page=page, status=status, role_id=role_id, search=search)


@router.get("/{membership_id}", response_model=MemberRead, summary="Get a member",
            description="Requires `user.view`.", responses=error_responses(401, 403, 404, 422))
def get_member(membership_id: uuid.UUID, db: TenantDb, ctx: CanView) -> MemberRead:
    return member_service.get_member(db, membership_id)


@router.patch(
    "/{membership_id}",
    response_model=MemberRead,
    summary="Change a member's role or status",
    description=(
        "Assign a role and/or disable / re-enable the membership. Requires `user.manage`. "
        "You cannot modify yourself, act on a member holding permissions you lack, or assign "
        "a role with permissions you lack (403). The company must keep one active Company "
        "Administrator (409 last_admin). Takes effect on the member's next request. Audited."
    ),
    responses=error_responses(401, 403, 404, 409, 422),
)
def update_member(membership_id: uuid.UUID, body: MemberUpdate, db: TenantDb, ctx: CanManage,
                  ip: ClientInet) -> MemberRead:
    return member_service.update_member(db, ctx, membership_id, body, ip)
