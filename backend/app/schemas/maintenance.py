"""Maintenance requests and preventive maintenance plans."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

from app.schemas.equipment import _Input, _require_any

Priority = Literal["low", "medium", "high", "critical"]
RequestStatus = Literal["submitted", "under_review", "approved", "rejected", "converted"]
PlanFrequency = Literal["daily", "weekly", "monthly", "quarterly", "annually", "custom_days"]


class EquipmentRef(BaseModel):
    id: uuid.UUID
    asset_code: str
    name: str
    archived: bool = False


class PersonRef(BaseModel):
    membership_id: uuid.UUID
    full_name: str | None = Field(description="Null if the member is not visible (should not happen).")


class StatusChange(BaseModel):
    from_status: str | None
    to_status: str
    changed_by: PersonRef | None
    note: str | None
    changed_at: datetime


# ------------------------------------------------------------------------ requests


class RequestCreate(_Input):
    equipment_id: uuid.UUID
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=10_000)
    priority: Priority = "medium"


class RequestUpdate(_Input):
    """Requester: while ``submitted``. Reviewer: while submitted, under review or approved
    (equipment only while submitted)."""

    equipment_id: uuid.UUID | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, min_length=1, max_length=10_000)
    priority: Priority | None = None

    @model_validator(mode="after")
    def _check(self) -> RequestUpdate:
        _require_any(self, ("equipment_id", "title", "description", "priority"))
        return self


class ReviewNote(_Input):
    note: str | None = Field(default=None, max_length=2000)


class RequestReject(_Input):
    reason: str = Field(min_length=1, max_length=2000)


class ConvertRequest(_Input):
    """Work order created from the request; omitted fields are taken from the request."""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10_000)
    priority: Priority | None = None
    due_at: datetime | None = None
    assignee_membership_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20,
                                                     description="Requires `work_order.assign`.")
    tasks: list[Annotated[str, Field(min_length=1, max_length=2000)]] = Field(
        default_factory=list, max_length=100, description="Checklist items.")
    note: str | None = Field(default=None, max_length=2000)


class RequestRead(BaseModel):
    id: uuid.UUID
    reference: str
    equipment: EquipmentRef
    title: str
    description: str
    priority: Priority
    status: RequestStatus
    requested_by: PersonRef
    reviewed_by: PersonRef | None
    reviewed_at: datetime | None
    rejection_reason: str | None
    work_order_ids: list[uuid.UUID]
    attachment_count: int
    created_at: datetime
    updated_at: datetime


class RequestDetail(RequestRead):
    status_history: list[StatusChange]


class AttachmentRead(BaseModel):
    id: uuid.UUID
    request_id: uuid.UUID
    attachment_type: Literal["photo", "document"]
    file_name: str
    content_type: str | None
    size_bytes: int | None
    uploaded_by: PersonRef | None
    created_at: datetime


# ------------------------------------------------------------------------ plans


class PlanTaskInput(_Input):
    description: str = Field(min_length=1, max_length=2000)


class PlanCreate(_Input):
    equipment_id: uuid.UUID
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10_000)
    frequency: PlanFrequency
    interval_value: int = Field(default=1, ge=1, le=366,
                                description="Every N periods (custom_days: every N days).")
    start_date: date
    next_due_date: date | None = Field(default=None, description="Defaults to the first occurrence "
                                       "on or after today (company time zone), never before start_date.")
    assigned_membership_id: uuid.UUID | None = Field(
        default=None, description="Technician assigned to every generated work order.")
    tasks: list[PlanTaskInput] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def _check(self) -> PlanCreate:
        if self.next_due_date is not None and self.next_due_date < self.start_date:
            raise ValueError("next_due_date cannot be before start_date")
        return self


class PlanUpdate(_Input):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10_000)
    frequency: PlanFrequency | None = None
    interval_value: int | None = Field(default=None, ge=1, le=366)
    start_date: date | None = None
    next_due_date: date | None = None
    assigned_membership_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _check(self) -> PlanUpdate:
        _require_any(self, ("name", "frequency", "interval_value", "start_date", "next_due_date"))
        return self


class PlanTasksReplace(_Input):
    tasks: list[PlanTaskInput] = Field(max_length=100)


class PlanTaskRead(BaseModel):
    id: uuid.UUID
    sequence_number: int
    description: str


class PlanRead(BaseModel):
    id: uuid.UUID
    equipment: EquipmentRef
    name: str
    description: str | None
    frequency: PlanFrequency
    interval_value: int
    start_date: date
    next_due_date: date
    assigned_to: PersonRef | None
    is_active: bool
    tasks: list[PlanTaskRead]
    work_order_count: int
    created_at: datetime
    updated_at: datetime


class GenerateRequest(_Input):
    due_date: date | None = Field(default=None, description="An occurrence of the schedule; "
                                  "defaults to the plan's next due date.")


class GenerateDue(_Input):
    through: date | None = Field(default=None, description="Generate occurrences due up to this date "
                                 "(default: today in the company time zone; at most 31 days ahead).")


class GeneratedWorkOrder(BaseModel):
    plan_id: uuid.UUID
    due_date: date
    work_order_id: uuid.UUID
    reference: str
    created: bool = Field(description="False if this occurrence already had a work order.")


class GenerateResult(BaseModel):
    generated: list[GeneratedWorkOrder]
    skipped_overdue: int = Field(description="Missed occurrences that were not generated "
                                 "(only the latest overdue occurrence of each plan is).")
    next_due_dates: dict[uuid.UUID, date]
