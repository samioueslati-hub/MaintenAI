"""Pieces shared by the request, plan and work-order services."""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import AppError, Conflict
from app.models import Equipment, MaintenanceRequestStatusHistory, WorkOrderStatusHistory
from app.repositories import people
from app.repositories.equipment import get as get_equipment
from app.schemas.maintenance import EquipmentRef, PersonRef, StatusChange

CLOCK_SKEW = timedelta(minutes=5)  # client timestamps may be this far in the future


class InvalidEquipment(AppError):
    status, code = 422, "invalid_equipment"
    detail = "The equipment does not exist in this company or is archived."


class InvalidAssignee(AppError):
    status, code = 422, "invalid_assignee"
    detail = ("The member is not an active member of this company allowed to execute work orders "
              "(work_order.execute or work_order.manage).")


class InvalidTransition(Conflict):
    code = "invalid_status_transition"

    def __init__(self, entity: str, current: str, target: str) -> None:
        super().__init__(f"The {entity} cannot go from '{current}' to '{target}'.")


EXECUTOR_PERMISSIONS = ("work_order.execute", "work_order.manage")


def active_equipment(db: Session, equipment_id: uuid.UUID) -> Equipment:
    """Locked FOR SHARE until COMMIT, so the equipment cannot be archived meanwhile."""
    equipment = get_equipment(db, equipment_id, for_share=True)
    if equipment is None or equipment.archived_at is not None:
        raise InvalidEquipment()
    return equipment


def ensure_executor(db: Session, membership_id: uuid.UUID) -> None:
    if not people.has_any_permission(db, membership_id, EXECUTOR_PERMISSIONS):
        raise InvalidAssignee()


def equipment_ref(equipment: Equipment) -> EquipmentRef:
    return EquipmentRef(id=equipment.id, asset_code=equipment.asset_code, name=equipment.name,
                        archived=equipment.archived_at is not None)


def person(names: dict[uuid.UUID, str], membership_id: uuid.UUID | None) -> PersonRef | None:
    if membership_id is None:
        return None
    return PersonRef(membership_id=membership_id, full_name=names.get(membership_id))


def status_changes(db: Session, rows: list[MaintenanceRequestStatusHistory] | list[WorkOrderStatusHistory]
                   ) -> list[StatusChange]:
    names = people.names(db, (r.changed_by_membership_id for r in rows))
    return [StatusChange(from_status=r.from_status, to_status=r.to_status,
                         changed_by=person(names, r.changed_by_membership_id), note=r.note,
                         changed_at=r.changed_at) for r in rows]


def change_status(db: Session, obj, status: str, note: str | None) -> None:
    """Sets ``status`` and flushes, so the history trigger records ``note`` with it."""
    people.set_status_note(db, note)
    obj.status = status
    db.flush()
    people.set_status_note(db, None)


def company_today(db: Session):
    """Today's date in the company's time zone."""
    return db.scalar(text("SELECT (now() AT TIME ZONE c.timezone)::date FROM companies c "
                          "WHERE c.id = app.current_company_id()"))
