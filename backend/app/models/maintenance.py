"""Maintenance requests (with status history and attachments) and preventive plans."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    FetchedValue,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import (
    Base,
    CreatedAtMixin,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    enum_check,
    tenant_fk,
    tenant_key,
)

if TYPE_CHECKING:
    from app.models.work_orders import WorkOrder


class Priority(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class RequestStatus(StrEnum):
    SUBMITTED = "submitted"
    UNDER_REVIEW = "under_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    CONVERTED = "converted"  # "Converted to Work Order"


class AttachmentType(StrEnum):
    PHOTO = "photo"
    DOCUMENT = "document"


class PlanFrequency(StrEnum):
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    ANNUALLY = "annually"
    CUSTOM_DAYS = "custom_days"  # every interval_value calendar days


class MaintenanceRequest(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """A reported problem. Separate from work orders; one request may produce several
    work orders (work_orders.request_id). ``reference`` is assigned by a trigger and
    every status change is written to maintenance_request_status_history by a trigger."""

    __tablename__ = "maintenance_requests"
    __table_args__ = (
        tenant_key(),
        UniqueConstraint("company_id", "reference"),
        tenant_fk("equipment_id", "equipment"),
        tenant_fk("requested_by_membership_id", "company_memberships"),
        tenant_fk("reviewed_by_membership_id", "company_memberships"),
        Index("ix_maintenance_requests_company_id_status", "company_id", "status"),
        Index("ix_maintenance_requests_company_id_equipment_id", "company_id", "equipment_id"),
        Index(
            "ix_maintenance_requests_company_id_requested_by",
            "company_id",
            "requested_by_membership_id",
        ),
        enum_check("priority", Priority),
        enum_check("status", RequestStatus),
        CheckConstraint("length(btrim(title)) > 0", name="title_not_blank"),
        CheckConstraint(
            "status <> 'rejected' OR rejection_reason IS NOT NULL", name="rejection_has_reason"
        ),
    )

    reference: Mapped[str] = mapped_column(String(32), nullable=False, server_default=FetchedValue())
    equipment_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    requested_by_membership_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    priority: Mapped[str] = mapped_column(String(32), nullable=False, server_default="medium")
    status: Mapped[str] = mapped_column(String(32), nullable=False, server_default="submitted")
    reviewed_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejection_reason: Mapped[str | None] = mapped_column(Text)

    status_history: Mapped[list[MaintenanceRequestStatusHistory]] = relationship(
        primaryjoin="MaintenanceRequest.id == foreign(MaintenanceRequestStatusHistory.request_id)",
        order_by="MaintenanceRequestStatusHistory.changed_at",
        viewonly=True,
    )
    work_orders: Mapped[list[WorkOrder]] = relationship(
        primaryjoin="MaintenanceRequest.id == foreign(WorkOrder.request_id)",
        viewonly=True,
    )


class MaintenanceRequestStatusHistory(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """Append-only; written exclusively by trigger app.trg_maintenance_request_status_history."""

    __tablename__ = "maintenance_request_status_history"
    __table_args__ = (
        tenant_fk("request_id", "maintenance_requests"),
        tenant_fk("changed_by_membership_id", "company_memberships"),
        Index(
            "ix_maintenance_request_status_history_request",
            "company_id",
            "request_id",
            "changed_at",
        ),
        CheckConstraint(
            "to_status IN ('submitted', 'under_review', 'approved', 'rejected', 'converted')",
            name="to_status_valid",
        ),
    )

    request_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(32))
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    changed_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    note: Mapped[str | None] = mapped_column(Text)
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class MaintenanceRequestAttachment(UUIDPrimaryKeyMixin, TenantMixin, CreatedAtMixin, Base):
    __tablename__ = "maintenance_request_attachments"
    __table_args__ = (
        tenant_fk("request_id", "maintenance_requests", ondelete="CASCADE"),
        tenant_fk("uploaded_by_membership_id", "company_memberships"),
        Index("ix_maintenance_request_attachments_request", "company_id", "request_id"),
        enum_check("attachment_type", AttachmentType),
        CheckConstraint("size_bytes IS NULL OR size_bytes >= 0", name="size_non_negative"),
    )

    request_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    attachment_type: Mapped[str] = mapped_column(String(32), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    content_type: Mapped[str | None] = mapped_column(String(127))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    uploaded_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)


class MaintenancePlan(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """Calendar-based preventive maintenance plan (meter-based scheduling is a later
    release). Recurrence = ``frequency`` x ``interval_value`` (custom_days = N days)."""

    __tablename__ = "maintenance_plans"
    __table_args__ = (
        tenant_key(),
        tenant_fk("equipment_id", "equipment"),
        tenant_fk("assigned_membership_id", "company_memberships"),
        Index("ix_maintenance_plans_company_id_equipment_id", "company_id", "equipment_id"),
        Index(
            "ix_maintenance_plans_due",
            "company_id",
            "next_due_date",
            postgresql_where=text("is_active"),
        ),
        enum_check("frequency", PlanFrequency),
        CheckConstraint("interval_value >= 1", name="interval_positive"),
        CheckConstraint("next_due_date >= start_date", name="next_due_not_before_start"),
        CheckConstraint("length(btrim(name)) > 0", name="name_not_blank"),
    )

    equipment_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    frequency: Mapped[str] = mapped_column(String(32), nullable=False)
    interval_value: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    next_due_date: Mapped[date] = mapped_column(Date, nullable=False)
    assigned_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))

    tasks: Mapped[list[MaintenancePlanTask]] = relationship(
        primaryjoin="MaintenancePlan.id == foreign(MaintenancePlanTask.plan_id)",
        order_by="MaintenancePlanTask.sequence_number",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class MaintenancePlanTask(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "maintenance_plan_tasks"
    __table_args__ = (
        tenant_key(),
        tenant_fk("plan_id", "maintenance_plans", ondelete="CASCADE"),
        UniqueConstraint("plan_id", "sequence_number"),
        CheckConstraint("sequence_number > 0", name="sequence_positive"),
        CheckConstraint("length(btrim(description)) > 0", name="description_not_blank"),
    )

    plan_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
