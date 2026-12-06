"""Roles: listing (for assignment) and custom role management."""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.core.errors import AppError, Conflict, Forbidden, NotFound
from app.db.tenant import TenantContext
from app.models import Role
from app.repositories import audit, roles
from app.schemas.company import PermissionRead, RoleCreate, RoleRead, RoleUpdate
from app.services.authorization import ensure_grantable


class RoleNotFound(NotFound):
    code = "role_not_found"
    detail = "The role was not found in this company."


class SystemRoleReadOnly(Forbidden):
    code = "system_role_readonly"
    detail = "System roles cannot be modified or deleted."


class RoleInUse(Conflict):
    code = "role_in_use"
    detail = "The role is assigned to members or referenced by invitations."


class UnknownPermission(AppError):
    status, code = 422, "unknown_permission"

    def __init__(self, codes: set[str]) -> None:
        super().__init__(f"Unknown permission codes: {', '.join(sorted(codes))}.")


def list_permissions(db: Session) -> list[PermissionRead]:
    return [PermissionRead(code=p.code, description=p.description) for p in roles.all_permissions(db)]


def _read(role: Role, permissions: set[str], member_count: int) -> RoleRead:
    return RoleRead(id=role.id, name=role.name, description=role.description,
                    is_system=role.is_system, template_key=role.template_key,
                    permissions=sorted(permissions), member_count=member_count)


def list_roles(db: Session) -> list[RoleRead]:
    rows = roles.list_with_counts(db)
    perms = roles.permissions_by_role(db, [r.id for r, _ in rows])
    return [_read(role, perms[role.id], count) for role, count in rows]


def get_role(db: Session, role_id: uuid.UUID) -> RoleRead:
    role = roles.get(db, role_id)
    if role is None:
        raise RoleNotFound()
    return _read(role, roles.permissions_of(db, role_id), roles.member_count(db, role_id))


def _resolve(db: Session, ctx: TenantContext, codes: list[str]) -> list[uuid.UUID]:
    wanted = set(codes)
    ids = roles.permission_ids(db, wanted)
    if unknown := wanted - ids.keys():
        raise UnknownPermission(unknown)
    ensure_grantable(ctx, wanted)
    return [ids[c] for c in sorted(wanted)]


def _editable(db: Session, ctx: TenantContext, role_id: uuid.UUID) -> tuple[Role, set[str]]:
    role = roles.get(db, role_id)
    if role is None:
        raise RoleNotFound()
    if role.is_system:
        raise SystemRoleReadOnly()
    current = roles.permissions_of(db, role.id)
    ensure_grantable(ctx, current)
    return role, current


def create_role(db: Session, ctx: TenantContext, data: RoleCreate, ip: str | None) -> RoleRead:
    permission_ids = _resolve(db, ctx, data.permissions)
    role = roles.create(db, name=data.name, description=data.description)
    roles.set_permissions(db, role, permission_ids)
    audit.record(db, action="role.created", entity_type="role", entity_id=role.id,
                 changes={"name": role.name, "permissions": sorted(set(data.permissions))},
                 ip_address=ip)
    return get_role(db, role.id)


def update_role(db: Session, ctx: TenantContext, role_id: uuid.UUID, data: RoleUpdate,
                ip: str | None) -> RoleRead:
    role, current = _editable(db, ctx, role_id)
    changes: dict[str, dict] = {}
    fields = data.model_fields_set
    if "name" in fields and data.name != role.name:
        changes["name"] = {"from": role.name, "to": data.name}
        role.name = data.name
    if "description" in fields and data.description != role.description:
        changes["description"] = {"from": role.description, "to": data.description}
        role.description = data.description
    if "permissions" in fields and set(data.permissions) != current:
        roles.set_permissions(db, role, _resolve(db, ctx, data.permissions))
        changes["permissions"] = {"added": sorted(set(data.permissions) - current),
                                  "removed": sorted(current - set(data.permissions))}
    if changes:
        db.flush()
        audit.record(db, action="role.updated", entity_type="role", entity_id=role.id,
                     changes=changes, ip_address=ip)
    return get_role(db, role.id)


def delete_role(db: Session, ctx: TenantContext, role_id: uuid.UUID, ip: str | None) -> None:
    role, current = _editable(db, ctx, role_id)
    if roles.member_count(db, role.id) or roles.invitation_count(db, role.id):
        raise RoleInUse()
    audit.record(db, action="role.deleted", entity_type="role", entity_id=role.id,
                 changes={"name": role.name, "permissions": sorted(current)}, ip_address=ip)
    roles.delete_role(db, role)
