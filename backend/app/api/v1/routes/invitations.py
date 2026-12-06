"""Employee invitations (company-scoped) and acceptance (user-scoped)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Query, status

from app.api.deps import ClientInet, PrincipalDep, TenantDb, UserDb, require_permission
from app.core.errors import error_responses
from app.core.mailer import Mailer, get_mailer
from app.db.tenant import TenantContext
from app.schemas.common import Page, PageParams, page_params
from app.schemas.company import (
    InvitationAccept,
    InvitationCreate,
    InvitationCreated,
    InvitationRead,
    MembershipRead,
)
from app.services import invitation_service

router = APIRouter(prefix="/companies/{company_id}/invitations", tags=["invitations"])
accept_router = APIRouter(prefix="/invitations", tags=["invitations"])

CanManage = Annotated[TenantContext, Depends(require_permission("user.manage"))]


@router.get("", response_model=Page[InvitationRead], summary="List invitations",
            description="Requires `user.manage`. Tokens are never returned.",
            responses=error_responses(401, 403, 422))
def list_invitations(
    db: TenantDb, ctx: CanManage, page: Annotated[PageParams, Depends(page_params)],
    pending_only: Annotated[bool, Query(description="Only pending (unexpired) invitations.")] = False,
) -> Page[InvitationRead]:
    return invitation_service.list_invitations(db, page=page, pending_only=pending_only)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=InvitationCreated,
    summary="Invite an employee",
    description=(
        "Creates an invitation for an e-mail address and role. Requires `user.manage`; the "
        "role's permissions must be a subset of yours. The token / accept_url is returned "
        "**once** and is not stored (only its hash). An expired pending invitation for the "
        "same e-mail is revoked automatically. Audited."
    ),
    responses=error_responses(401, 403, 409, 422),
)
def create_invitation(body: InvitationCreate, db: TenantDb, ctx: CanManage, ip: ClientInet,
                      background: BackgroundTasks,
                      mailer: Annotated[Mailer, Depends(get_mailer)]) -> InvitationCreated:
    created, message = invitation_service.create_invitation(db, ctx, body, ip)
    # Background tasks run after the response, i.e. after the transaction committed.
    background.add_task(mailer.send_invitation, message)
    return created


@router.post("/{invitation_id}/revoke", response_model=InvitationRead, summary="Revoke an invitation",
             description="Requires `user.manage`. Only pending (or expired) invitations. Audited.",
             responses=error_responses(401, 403, 404, 409, 422))
def revoke_invitation(invitation_id: uuid.UUID, db: TenantDb, ctx: CanManage,
                      ip: ClientInet) -> InvitationRead:
    return invitation_service.revoke_invitation(db, ctx, invitation_id, ip)


@accept_router.post(
    "/accept",
    response_model=MembershipRead,
    summary="Accept an invitation",
    description=(
        "The signed-in user joins the company. The invitation must be pending, unexpired and "
        "addressed to the user's e-mail; every failure returns the same 404 invitation_invalid."
    ),
    responses=error_responses(401, 404, 409, 422),
)
def accept_invitation(body: InvitationAccept, db: UserDb, principal: PrincipalDep) -> MembershipRead:
    return invitation_service.accept_invitation(db, principal.user_id, body.token)
