"""Company members: listing, role assignment, disabling / re-enabling."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.core.errors import NotFound
from app.db.tenant import TenantContext
from app.models import CompanyMembership, Role, User
from app.repositories import audit, members, roles
from app.schemas.common import Page, PageParams
from app.schemas.company import MemberRead, MemberUpdate
from app.services.authorization import UnknownRole, ensure_grantable, ensure_not_self, role_summary


class MemberNotFound(NotFound):
    code = "member_not_found"
    detail = "The member was not found in this company."


def _read(m: CompanyMembership, user: User, role: Role) -> MemberRead:
    return MemberRead(
        membership_id=m.id, user_id=m.user_id, email=user.email, full_name=user.full_name,
        status=m.status, joined_at=m.joined_at, disabled_at=m.disabled_at, role=role_summary(role),
    )


def list_members(db: Session, *, page: PageParams, status: str | None, role_id: uuid.UUID | None,
                 search: str | None) -> Page[MemberRead]:
    rows, total = members.page(db, status=status, role_id=role_id, search=search,
                               limit=page.limit, offset=page.offset)
    return Page[MemberRead](items=[_read(*row) for row in rows], total=total,
                            limit=page.limit, offset=page.offset)


def get_member(db: Session, membership_id: uuid.UUID) -> MemberRead:
    row = members.get(db, membership_id)
    if row is None:
        raise MemberNotFound()
    return _read(*row)


def update_member(db: Session, ctx: TenantContext, membership_id: uuid.UUID, data: MemberUpdate,
                  ip: str | None) -> MemberRead:
    ensure_not_self(ctx, membership_id)
    membership = members.get_for_update(db, membership_id)
    if membership is None:
        raise MemberNotFound()
    # Nobody may act on a member who holds permissions they do not hold themselves.
    ensure_grantable(ctx, roles.permissions_of(db, membership.role_id))

    changes: dict[str, dict] = {}
    if data.role_id is not None and data.role_id != membership.role_id:
        new_role = roles.get(db, data.role_id)
        if new_role is None:
            raise UnknownRole()
        ensure_grantable(ctx, roles.permissions_of(db, new_role.id))
        changes["role_id"] = {"from": membership.role_id, "to": new_role.id}
        membership.role_id = new_role.id

    if data.status is not None and data.status != membership.status:
        changes["status"] = {"from": membership.status, "to": data.status}
        membership.status = data.status
        membership.disabled_at = datetime.now(UTC) if data.status == "disabled" else None

    if changes:
        db.flush()  # the last-administrator trigger runs here (409 last_admin)
        audit.record(db, action="member.updated", entity_type="company_membership",
                     entity_id=membership.id, changes=changes, ip_address=ip)
    return get_member(db, membership_id)
