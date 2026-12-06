"""Rules shared by the company management services."""

from __future__ import annotations

import uuid

from app.core.errors import AppError, Forbidden
from app.db.tenant import TenantContext
from app.models import Role
from app.schemas.company import RoleSummary


class PrivilegeEscalation(Forbidden):
    code = "privilege_escalation"
    detail = "You cannot grant or manage permissions you do not hold yourself."


class CannotModifySelf(Forbidden):
    code = "cannot_modify_self"
    detail = "You cannot change your own role or status; ask another administrator."


class UnknownRole(AppError):
    status, code, detail = 422, "unknown_role", "The role does not exist in this company."


def ensure_grantable(ctx: TenantContext, permissions: set[str]) -> None:
    """The actor may only grant, assign or manage permission sets contained in their own.
    This makes user.manage / role.manage safe to delegate: they cannot be used to climb."""
    if not permissions <= ctx.permissions:
        raise PrivilegeEscalation()


def ensure_not_self(ctx: TenantContext, membership_id: uuid.UUID) -> None:
    if membership_id == ctx.membership_id:
        raise CannotModifySelf()


def role_summary(role: Role) -> RoleSummary:
    return RoleSummary(id=role.id, name=role.name, is_system=role.is_system,
                       template_key=role.template_key)
