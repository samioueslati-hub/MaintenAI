"""Dashboard KPIs."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field

from app.schemas.maintenance import PersonRef


class Period(BaseModel):
    date_from: date = Field(serialization_alias="from")
    date_to: date = Field(serialization_alias="to", description="Inclusive.")
    timezone: str = Field(description="Company time zone the dates are read in.")
    starts_at: datetime
    ends_at: datetime = Field(description="Exclusive.")


class WorkOrderKpis(BaseModel):
    open_by_status: dict[str, int] = Field(description="pending, assigned, in_progress, on_hold (now).")
    open_total: int
    overdue: int = Field(description="Open with due_at in the past (now).")
    created: int
    completed: int
    cancelled: int


class RequestKpis(BaseModel):
    awaiting_review: int = Field(description="submitted + under_review (now).")
    approved_not_converted: int
    created: int


class PreventiveKpis(BaseModel):
    plans_overdue: int = Field(description="Active plans whose next occurrence was not generated in time (now).")
    plans_due_next_7_days: int
    open_overdue: int = Field(description="Open preventive work orders past their due date (now).")
    due: int = Field(description="Preventive work orders due in the period (up to now), cancelled excluded.")
    completed_on_time: int
    compliance_percent: float | None = Field(description="completed_on_time / due.")


class ReliabilityKpis(BaseModel):
    corrective_created: int = Field(description="Failures in the period.")
    corrective_completed: int
    mttr_hours: float | None = Field(description="Mean time to repair: started_at -> completed_at of "
                                                 "corrective work orders completed in the period.")
    mean_response_hours: float | None = Field(description="created_at -> started_at of corrective work "
                                                          "orders started in the period.")
    downtime_hours: float
    unplanned_downtime_hours: float
    availability_percent: float | None = Field(description="1 - downtime / (active equipment x elapsed "
                                                           "period hours).")
    mtbf_hours: float | None = Field(description="(Equipment hours - unplanned downtime) / failures.")
    active_equipment: int


class CostKpis(BaseModel):
    """Interventions started in the period."""

    interventions: int
    labor_minutes: int
    labor_cost: Decimal
    other_cost: Decimal
    parts_cost: Decimal
    total_cost: Decimal


class InventoryKpis(BaseModel):
    active_parts: int
    low_stock: int
    stock_value: Decimal


class EquipmentKpi(BaseModel):
    id: uuid.UUID
    asset_code: str
    name: str
    corrective_work_orders: int
    downtime_hours: float


class TechnicianKpi(BaseModel):
    technician: PersonRef
    open_assigned: int = Field(description="Open work orders assigned now.")
    completed: int = Field(description="Assigned work orders completed in the period.")
    labor_minutes: int = Field(description="Intervention time recorded in the period.")


class Dashboard(BaseModel):
    generated_at: datetime
    period: Period
    work_orders: WorkOrderKpis
    requests: RequestKpis
    preventive: PreventiveKpis
    reliability: ReliabilityKpis
    costs: CostKpis
    inventory: InventoryKpis
    top_equipment: list[EquipmentKpi] = Field(description="Most corrective work orders in the period (max 5).")
    technicians: list[TechnicianKpi] = Field(description="Workload, busiest first (max 50).")
