"""Work orders, assignments, checklist, comments, interventions and equipment history."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

from app.schemas.equipment import _Input, _require_any
from app.schemas.maintenance import EquipmentRef, PersonRef, Priority, StatusChange

WorkType = Literal["preventive", "corrective"]
WorkOrderStatus = Literal["pending", "assigned", "in_progress", "on_hold", "completed", "cancelled"]
TargetStatus = Literal["in_progress", "on_hold", "completed", "cancelled"]
Money = Annotated[Decimal, Field(ge=0, le=Decimal("9999999999.99"), max_digits=12, decimal_places=2)]


class TaskInput(_Input):
    description: str = Field(min_length=1, max_length=2000)


class WorkOrderCreate(_Input):
    equipment_id: uuid.UUID | None = Field(default=None, description="Required unless request_id is given.")
    request_id: uuid.UUID | None = Field(default=None, description="An approved or converted request.")
    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10_000)
    work_type: WorkType = "corrective"
    priority: Priority = "medium"
    due_at: datetime | None = None
    assignee_membership_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20,
                                                     description="Requires `work_order.assign`.")
    tasks: list[TaskInput] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def _check(self) -> WorkOrderCreate:
        if self.equipment_id is None and self.request_id is None:
            raise ValueError("equipment_id or request_id is required")
        return self


class WorkOrderUpdate(_Input):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10_000)
    priority: Priority | None = None
    due_at: datetime | None = None

    @model_validator(mode="after")
    def _check(self) -> WorkOrderUpdate:
        _require_any(self, ("title", "priority"))
        return self


class StatusTransition(_Input):
    status: TargetStatus
    note: str | None = Field(default=None, max_length=2000,
                             description="Recorded in the status history; required to cancel.")
    completion_summary: str | None = Field(default=None, min_length=1, max_length=10_000,
                                           description="Required to complete.")

    @model_validator(mode="after")
    def _check(self) -> StatusTransition:
        if self.status == "completed" and not self.completion_summary:
            raise ValueError("completion_summary is required to complete a work order")
        if self.status == "cancelled" and not self.note:
            raise ValueError("note (the reason) is required to cancel a work order")
        return self


class AssignmentCreate(_Input):
    membership_id: uuid.UUID


class AssignmentRead(BaseModel):
    membership_id: uuid.UUID
    full_name: str | None
    assigned_by: PersonRef | None
    assigned_at: datetime


class TaskRead(BaseModel):
    id: uuid.UUID
    sequence_number: int
    description: str
    is_completed: bool
    completed_at: datetime | None
    completed_by: PersonRef | None
    notes: str | None
    from_plan: bool


class TaskUpdate(_Input):
    """``description``: `work_order.manage`. ``is_completed`` / ``notes``: also the
    assigned technicians, while the work order is in progress or on hold."""

    description: str | None = Field(default=None, min_length=1, max_length=2000)
    is_completed: bool | None = None
    notes: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _check(self) -> TaskUpdate:
        _require_any(self, ("description", "is_completed"))
        return self


class CommentCreate(_Input):
    body: str = Field(min_length=1, max_length=10_000)


class CommentRead(BaseModel):
    id: uuid.UUID
    author: PersonRef
    body: str
    created_at: datetime
    updated_at: datetime


class WorkOrderRead(BaseModel):
    id: uuid.UUID
    reference: str
    equipment: EquipmentRef
    request_id: uuid.UUID | None
    plan_id: uuid.UUID | None
    plan_due_date: date | None
    title: str
    description: str | None
    work_type: WorkType
    priority: Priority
    status: WorkOrderStatus
    due_at: datetime | None
    is_overdue: bool
    started_at: datetime | None
    completed_at: datetime | None
    cancelled_at: datetime | None
    completion_summary: str | None
    created_by: PersonRef | None
    assignees: list[AssignmentRead]
    task_count: int
    tasks_completed: int
    created_at: datetime
    updated_at: datetime


class WorkOrderDetail(WorkOrderRead):
    tasks: list[TaskRead]
    status_history: list[StatusChange]


# ------------------------------------------------------------------------ interventions


class InterventionCreate(_Input):
    work_performed: str = Field(min_length=1, max_length=10_000)
    failure_symptoms: str | None = Field(default=None, max_length=10_000)
    root_cause: str | None = Field(default=None, max_length=10_000)
    started_at: datetime
    completed_at: datetime | None = None
    labor_minutes: int | None = Field(default=None, ge=0, le=60 * 24 * 31,
                                      description="Defaults to completed_at - started_at.")
    labor_cost: Money = Decimal(0)
    other_cost: Money = Decimal(0)
    performed_by_membership_id: uuid.UUID | None = Field(
        default=None, description="Defaults to you. Another technician requires `work_order.manage`.")

    @model_validator(mode="after")
    def _check(self) -> InterventionCreate:
        if self.completed_at is not None and self.completed_at < self.started_at:
            raise ValueError("completed_at cannot be before started_at")
        return self


class InterventionUpdate(_Input):
    work_performed: str | None = Field(default=None, min_length=1, max_length=10_000)
    failure_symptoms: str | None = Field(default=None, max_length=10_000)
    root_cause: str | None = Field(default=None, max_length=10_000)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    labor_minutes: int | None = Field(default=None, ge=0, le=60 * 24 * 31)
    labor_cost: Money | None = None
    other_cost: Money | None = None

    @model_validator(mode="after")
    def _check(self) -> InterventionUpdate:
        _require_any(self, ("work_performed", "started_at", "labor_cost", "other_cost"))
        return self


class InterventionRead(BaseModel):
    id: uuid.UUID
    work_order_id: uuid.UUID
    performed_by: PersonRef
    work_performed: str
    failure_symptoms: str | None
    root_cause: str | None
    started_at: datetime
    completed_at: datetime | None
    labor_minutes: int | None
    labor_cost: Decimal
    other_cost: Decimal
    parts_cost: Decimal
    created_at: datetime
    updated_at: datetime


# ------------------------------------------------------------------------ equipment history


class HistoryEntry(BaseModel):
    work_order_id: uuid.UUID
    reference: str
    title: str
    work_type: WorkType
    status: WorkOrderStatus
    request_reference: str | None
    plan_id: uuid.UUID | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    completion_summary: str | None
    interventions: int
    labor_minutes: int
    labor_cost: Decimal
    other_cost: Decimal
    parts_cost: Decimal
    technicians: list[PersonRef]


class HistoryTotals(BaseModel):
    work_orders: int
    completed: int
    corrective: int
    preventive: int
    interventions: int
    labor_minutes: int
    labor_cost: Decimal
    other_cost: Decimal
    parts_cost: Decimal


class EquipmentHistory(BaseModel):
    equipment: EquipmentRef
    totals: HistoryTotals
    items: list[HistoryEntry]
    total: int
    limit: int
    offset: int
