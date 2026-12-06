"""Equipment register and QR codes."""

from __future__ import annotations

import io
import secrets
import uuid
from datetime import UTC, datetime
from typing import Literal

import segno
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError, Conflict, NotFound
from app.db.tenant import TenantContext
from app.models import Department, Equipment, EquipmentCategory
from app.repositories import audit
from app.repositories import equipment as repo
from app.schemas.common import Page, PageParams
from app.schemas.equipment import EquipmentCreate, EquipmentRead, EquipmentUpdate, GroupSummary
from app.services.group_service import CATEGORY, DEPARTMENT, Kind

_AUDITED = ("asset_code", "name", "department_id", "category_id", "manufacturer", "model",
            "serial_number", "location", "description", "criticality", "status", "installation_date")


class EquipmentNotFound(NotFound):
    code = "equipment_not_found"
    detail = "The equipment was not found in this company."


class EquipmentArchived(Conflict):
    code = "equipment_archived"
    detail = "The equipment is archived; restore it first."


class InvalidGroup(AppError):
    status = 422

    def __init__(self, kind: Kind) -> None:
        super().__init__(f"The {kind.entity} does not exist in this company or is archived.",
                         code=f"invalid_{kind.entity}")


def _summary(group) -> GroupSummary | None:
    if group is None:
        return None
    return GroupSummary(id=group.id, name=group.name, archived=group.archived_at is not None)


def _read_many(db: Session, rows: list[tuple[Equipment, int]]) -> list[EquipmentRead]:
    departments = repo.groups_by_id(db, Department, {e.department_id for e, _ in rows if e.department_id})
    categories = repo.groups_by_id(db, EquipmentCategory, {e.category_id for e, _ in rows if e.category_id})
    return [
        EquipmentRead(
            id=e.id, asset_code=e.asset_code, name=e.name,
            department=_summary(departments.get(e.department_id)),
            category=_summary(categories.get(e.category_id)),
            manufacturer=e.manufacturer, model=e.model, serial_number=e.serial_number,
            location=e.location, description=e.description, criticality=e.criticality,
            status=e.status, installation_date=e.installation_date, qr_token=e.qr_token,
            archived_at=e.archived_at, document_count=docs, created_at=e.created_at,
            updated_at=e.updated_at,
        )
        for e, docs in rows
    ]


def _read(db: Session, equipment: Equipment) -> EquipmentRead:
    return _read_many(db, [(equipment, repo.document_count(db, equipment.id))])[0]


def _active_group(db: Session, kind: Kind, group_id: uuid.UUID | None) -> None:
    """The group must be active. It is locked FOR SHARE until COMMIT: archiving takes
    FOR UPDATE and counts active equipment, so it either waits for this assignment (and
    then sees it) or has already committed (and this check sees it archived)."""
    if group_id is None:
        return
    group = repo.get_group(db, kind.model, group_id, for_share=True)
    if group is None or group.archived_at is not None:
        raise InvalidGroup(kind)


def _load(db: Session, equipment_id: uuid.UUID, *, for_update: bool = False,
          for_share: bool = False) -> Equipment:
    equipment = repo.get(db, equipment_id, for_update=for_update, for_share=for_share)
    if equipment is None:
        raise EquipmentNotFound()
    return equipment


def list_equipment(db: Session, *, page: PageParams, include_archived: bool, status: str | None,
                   criticality: str | None, department_id: uuid.UUID | None,
                   category_id: uuid.UUID | None, search: str | None) -> Page[EquipmentRead]:
    rows, total = repo.page(db, include_archived=include_archived, status=status, criticality=criticality,
                            department_id=department_id, category_id=category_id, search=search,
                            limit=page.limit, offset=page.offset)
    return Page[EquipmentRead](items=_read_many(db, rows), total=total, limit=page.limit, offset=page.offset)


def get_equipment(db: Session, equipment_id: uuid.UUID) -> EquipmentRead:
    return _read(db, _load(db, equipment_id))


def create_equipment(db: Session, data: EquipmentCreate, ip: str | None) -> EquipmentRead:
    _active_group(db, DEPARTMENT, data.department_id)
    _active_group(db, CATEGORY, data.category_id)
    equipment = repo.add(db, Equipment(**data.model_dump()))  # asset code clash -> 409
    audit.record(db, action="equipment.created", entity_type="equipment", entity_id=equipment.id,
                 changes={"asset_code": equipment.asset_code, "name": equipment.name}, ip_address=ip)
    return _read(db, equipment)


def update_equipment(db: Session, equipment_id: uuid.UUID, data: EquipmentUpdate, ip: str | None) -> EquipmentRead:
    equipment = _load(db, equipment_id, for_update=True)
    if equipment.archived_at is not None:
        raise EquipmentArchived()
    fields = data.model_fields_set
    if "department_id" in fields and data.department_id != equipment.department_id:
        _active_group(db, DEPARTMENT, data.department_id)
    if "category_id" in fields and data.category_id != equipment.category_id:
        _active_group(db, CATEGORY, data.category_id)
    changes = {}
    for field in fields:
        value = getattr(data, field)
        if getattr(equipment, field) != value:
            changes[field] = {"from": getattr(equipment, field), "to": value}
            setattr(equipment, field, value)
    if changes:
        repo.flush_refresh(db, equipment)
        audit.record(db, action="equipment.updated", entity_type="equipment", entity_id=equipment.id,
                     changes={k: v for k, v in changes.items() if k in _AUDITED}, ip_address=ip)
    return _read(db, equipment)


def archive_equipment(db: Session, equipment_id: uuid.UUID, ip: str | None) -> EquipmentRead:
    equipment = _load(db, equipment_id, for_update=True)
    if equipment.archived_at is not None:
        raise EquipmentArchived()
    equipment.archived_at = datetime.now(UTC)
    repo.flush_refresh(db, equipment)
    audit.record(db, action="equipment.archived", entity_type="equipment", entity_id=equipment.id,
                 ip_address=ip)
    return _read(db, equipment)


def restore_equipment(db: Session, equipment_id: uuid.UUID, ip: str | None) -> EquipmentRead:
    equipment = _load(db, equipment_id, for_update=True)
    if equipment.archived_at is None:
        raise Conflict("The equipment is not archived.", code="equipment_not_archived")
    equipment.archived_at = None
    repo.flush_refresh(db, equipment)
    audit.record(db, action="equipment.restored", entity_type="equipment", entity_id=equipment.id,
                 ip_address=ip)
    return _read(db, equipment)


# ------------------------------------------------------------------------ QR codes


def qr_payload(company_id: uuid.UUID, token: str) -> str:
    """What the QR code encodes. The token is opaque and carries no data; resolving it
    always requires a signed-in member of the company (``lookup_by_qr``)."""
    base = get_settings().frontend_url
    return f"{base}/scan/{company_id}/{token}" if base else f"MAINTENAI:EQ:{company_id}:{token}"


def qr_image(ctx: TenantContext, db: Session, equipment_id: uuid.UUID,
             fmt: Literal["svg", "png"], scale: int) -> tuple[bytes, str]:
    equipment = _load(db, equipment_id)
    qr = segno.make(qr_payload(ctx.company_id, equipment.qr_token), error="m")
    buffer = io.BytesIO()
    qr.save(buffer, kind=fmt, scale=scale, border=2)
    return buffer.getvalue(), "image/svg+xml" if fmt == "svg" else "image/png"


def regenerate_qr(db: Session, equipment_id: uuid.UUID, ip: str | None) -> EquipmentRead:
    """Invalidates printed labels (e.g. a label was copied or misplaced)."""
    equipment = _load(db, equipment_id, for_update=True)
    if equipment.archived_at is not None:
        raise EquipmentArchived()
    equipment.qr_token = secrets.token_urlsafe(24)  # 192 bits, 32 characters
    repo.flush_refresh(db, equipment)
    audit.record(db, action="equipment.qr_regenerated", entity_type="equipment", entity_id=equipment.id,
                 ip_address=ip)
    return _read(db, equipment)


def lookup_by_qr(db: Session, token: str) -> EquipmentRead:
    equipment = repo.by_qr_token(db, token)  # RLS: only this company's equipment
    if equipment is None:
        raise EquipmentNotFound()
    return _read(db, equipment)
