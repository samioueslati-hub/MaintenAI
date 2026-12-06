"""Departments and equipment categories (same lifecycle: create, rename, archive, restore)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotFound
from app.models import Department, EquipmentCategory
from app.repositories import audit
from app.repositories import equipment as repo
from app.schemas.equipment import GroupCreate, GroupRead, GroupUpdate, GroupWithCount


@dataclass(frozen=True, slots=True)
class Kind:
    model: type
    entity: str  # audit entity type and error-code prefix

    def not_found(self) -> NotFound:
        return NotFound(f"The {self.entity} was not found in this company.", code=f"{self.entity}_not_found")

    def archived(self) -> Conflict:
        return Conflict(f"The {self.entity} is archived; restore it first.", code=f"{self.entity}_archived")


DEPARTMENT = Kind(Department, "department")
CATEGORY = Kind(EquipmentCategory, "category")


def list_groups(db: Session, kind: Kind, *, include_archived: bool) -> list[GroupWithCount]:
    return [
        GroupWithCount(**GroupRead.model_validate(group).model_dump(), equipment_count=count)
        for group, count in repo.list_groups(db, kind.model, include_archived=include_archived)
    ]


def get_group(db: Session, kind: Kind, group_id: uuid.UUID) -> GroupRead:
    group = repo.get_group(db, kind.model, group_id)
    if group is None:
        raise kind.not_found()
    return GroupRead.model_validate(group)


def create_group(db: Session, kind: Kind, data: GroupCreate, ip: str | None) -> GroupRead:
    group = repo.add(db, kind.model(name=data.name, description=data.description))
    audit.record(db, action=f"{kind.entity}.created", entity_type=kind.entity, entity_id=group.id,
                 changes={"name": group.name}, ip_address=ip)
    return GroupRead.model_validate(group)


def update_group(db: Session, kind: Kind, group_id: uuid.UUID, data: GroupUpdate, ip: str | None) -> GroupRead:
    group = repo.get_group(db, kind.model, group_id, for_update=True)
    if group is None:
        raise kind.not_found()
    if group.archived_at is not None:
        raise kind.archived()
    changes = {}
    for field in data.model_fields_set:
        value = getattr(data, field)
        if getattr(group, field) != value:
            changes[field] = {"from": getattr(group, field), "to": value}
            setattr(group, field, value)
    if changes:
        repo.flush_refresh(db, group)
        audit.record(db, action=f"{kind.entity}.updated", entity_type=kind.entity, entity_id=group.id,
                     changes=changes, ip_address=ip)
    return GroupRead.model_validate(group)


def archive_group(db: Session, kind: Kind, group_id: uuid.UUID, ip: str | None) -> GroupRead:
    group = repo.get_group(db, kind.model, group_id, for_update=True)
    if group is None:
        raise kind.not_found()
    if group.archived_at is not None:
        raise kind.archived()
    in_use = dict((g.id, n) for g, n in repo.list_groups(db, kind.model, include_archived=False)).get(group.id, 0)
    if in_use:
        raise Conflict(f"{in_use} active equipment item(s) still belong to this {kind.entity}; "
                       "reassign or archive them first.", code=f"{kind.entity}_in_use")
    group.archived_at = datetime.now(UTC)
    repo.flush_refresh(db, group)
    audit.record(db, action=f"{kind.entity}.archived", entity_type=kind.entity, entity_id=group.id,
                 ip_address=ip)
    return GroupRead.model_validate(group)


def restore_group(db: Session, kind: Kind, group_id: uuid.UUID, ip: str | None) -> GroupRead:
    group = repo.get_group(db, kind.model, group_id, for_update=True)
    if group is None:
        raise kind.not_found()
    if group.archived_at is None:
        raise Conflict(f"The {kind.entity} is not archived.", code=f"{kind.entity}_not_archived")
    group.archived_at = None
    repo.flush_refresh(db, group)  # an active namesake -> 409 <entity>_name_taken
    audit.record(db, action=f"{kind.entity}.restored", entity_type=kind.entity, entity_id=group.id,
                 ip_address=ip)
    return GroupRead.model_validate(group)
