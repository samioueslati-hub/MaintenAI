"""Work orders, their status history, assignments, task snapshots, comments,
interventions and equipment downtime."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    FetchedValue,
    Index,
    Integer,
    Numeric,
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
from app.models.maintenance import Priority

if TYPE_CHECKING:
    from app.models.equipment import Equipment
    from app.models.inventory import InterventionPart

MONEY = Numeric(12, 2)


class WorkType(StrEnum):
    PREVENTIVE = "preventive"
    CORRECTIVE = "corrective"


class WorkOrderStatus(StrEnum):
    PENDING = "pending"
    ASSIGNED = "assigned"
    IN_PROGRESS = "in_progress"
    ON_HOLD = "on_hold"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class WorkOrder(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """The central operational record.

    * ``request_id`` - optional origin request (a request may yield many work orders).
    * ``plan_id`` + ``plan_due_date`` - set together for plan-generated work orders;
      UNIQUE(plan_id, plan_due_date) makes recurring generation idempotent.
    * ``reference`` - assigned by trigger (WO-<year>-<seq>), unique per company.
    * Status changes are recorded by trigger in work_order_status_history.
    """

    __tablename__ = "work_orders"
    __table_args__ = (
        tenant_key(),
        UniqueConstraint("company_id", "reference"),
        tenant_fk("equipment_id", "equipment"),
        tenant_fk("request_id", "maintenance_requests"),
        tenant_fk("plan_id", "maintenance_plans"),
        tenant_fk("created_by_membership_id", "company_memberships"),
        Index(
            "uq_work_orders_plan_occurrence",
            "plan_id",
            "plan_due_date",
            unique=True,
            postgresql_where=text("plan_id IS NOT NULL"),
        ),
        Index("ix_work_orders_company_id_status", "company_id", "status"),
        Index("ix_work_orders_company_id_equipment_id", "company_id", "equipment_id", "created_at"),
        Index(
            "ix_work_orders_company_id_request_id",
            "company_id",
            "request_id",
            postgresql_where=text("request_id IS NOT NULL"),
        ),
        Index("ix_work_orders_company_id_due_at", "company_id", "due_at"),
        enum_check("work_type", WorkType),
        enum_check("priority", Priority),
        enum_check("status", WorkOrderStatus),
        CheckConstraint("length(btrim(title)) > 0", name="title_not_blank"),
        CheckConstraint("(plan_id IS NULL) = (plan_due_date IS NULL)", name="plan_occurrence_pair"),
        CheckConstraint("plan_id IS NULL OR work_type = 'preventive'", name="plan_implies_preventive"),
        CheckConstraint(
            "status <> 'completed' OR (completed_at IS NOT NULL "
            "AND completion_summary IS NOT NULL AND length(btrim(completion_summary)) > 0)",
            name="completed_requires_summary",
        ),
        CheckConstraint(
            "status <> 'cancelled' OR cancelled_at IS NOT NULL", name="cancelled_requires_timestamp"
        ),
        CheckConstraint(
            "completed_at IS NULL OR started_at IS NULL OR completed_at >= started_at",
            name="completed_after_started",
        ),
    )

    reference: Mapped[str] = mapped_column(String(32), nullable=False, server_default=FetchedValue())
    equipment_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    request_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    plan_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    plan_due_date: Mapped[date | None] = mapped_column(Date)
    created_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    work_type: Mapped[str] = mapped_column(String(32), nullable=False)
    priority: Mapped[str] = mapped_column(String(32), nullable=False, server_default="medium")
    status: Mapped[str] = mapped_column(String(32), nullable=False, server_default="pending")
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completion_summary: Mapped[str | None] = mapped_column(Text)

    equipment: Mapped[Equipment] = relationship(
        back_populates="work_orders",
        primaryjoin="Equipment.id == foreign(WorkOrder.equipment_id)",
    )
    tasks: Mapped[list[WorkOrderTask]] = relationship(
        primaryjoin="WorkOrder.id == foreign(WorkOrderTask.work_order_id)",
        order_by="WorkOrderTask.sequence_number",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    assignments: Mapped[list[WorkOrderAssignment]] = relationship(
        primaryjoin="WorkOrder.id == foreign(WorkOrderAssignment.work_order_id)",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    interventions: Mapped[list[Intervention]] = relationship(
        back_populates="work_order",
        primaryjoin="WorkOrder.id == foreign(Intervention.work_order_id)",
        order_by="Intervention.started_at",
    )
    status_history: Mapped[list[WorkOrderStatusHistory]] = relationship(
        primaryjoin="WorkOrder.id == foreign(WorkOrderStatusHistory.work_order_id)",
        order_by="WorkOrderStatusHistory.changed_at",
        viewonly=True,
    )


class WorkOrderStatusHistory(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """Append-only; written exclusively by trigger app.trg_work_order_status_history."""

    __tablename__ = "work_order_status_history"
    __table_args__ = (
        tenant_fk("work_order_id", "work_orders"),
        tenant_fk("changed_by_membership_id", "company_memberships"),
        Index(
            "ix_work_order_status_history_work_order",
            "company_id",
            "work_order_id",
            "changed_at",
        ),
        CheckConstraint(
            "to_status IN ('pending', 'assigned', 'in_progress', 'on_hold', 'completed', 'cancelled')",
            name="to_status_valid",
        ),
    )

    work_order_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(32))
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    changed_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    note: Mapped[str | None] = mapped_column(Text)
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class WorkOrderAssignment(UUIDPrimaryKeyMixin, TenantMixin, CreatedAtMixin, Base):
    __tablename__ = "work_order_assignments"
    __table_args__ = (
        tenant_key(),
        tenant_fk("work_order_id", "work_orders", ondelete="CASCADE"),
        tenant_fk("membership_id", "company_memberships"),
        tenant_fk("assigned_by_membership_id", "company_memberships"),
        UniqueConstraint("work_order_id", "membership_id"),
        Index("ix_work_order_assignments_company_id_membership_id", "company_id", "membership_id"),
    )

    work_order_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    membership_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    assigned_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)


class WorkOrderTask(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """Checklist item. For plan-generated work orders this is a *snapshot* copied from
    maintenance_plan_tasks at generation time; ``source_plan_task_id`` is lineage only
    (deliberately no FK) so later plan edits never alter historical work orders."""

    __tablename__ = "work_order_tasks"
    __table_args__ = (
        tenant_key(),
        tenant_fk("work_order_id", "work_orders", ondelete="CASCADE"),
        tenant_fk("completed_by_membership_id", "company_memberships"),
        UniqueConstraint("work_order_id", "sequence_number"),
        CheckConstraint("sequence_number > 0", name="sequence_positive"),
        CheckConstraint("length(btrim(description)) > 0", name="description_not_blank"),
        CheckConstraint("is_completed = (completed_at IS NOT NULL)", name="completion_consistent"),
    )

    work_order_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    source_plan_task_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    is_completed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    notes: Mapped[str | None] = mapped_column(Text)


class WorkOrderComment(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "work_order_comments"
    __table_args__ = (
        tenant_fk("work_order_id", "work_orders", ondelete="CASCADE"),
        tenant_fk("author_membership_id", "company_memberships"),
        Index("ix_work_order_comments_work_order", "company_id", "work_order_id", "created_at"),
        CheckConstraint("length(btrim(body)) > 0", name="body_not_blank"),
    )

    work_order_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    author_membership_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)


class Intervention(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """Work actually performed. Always belongs to a work order (and through it to the
    equipment). Costs are NUMERIC(12,2); parts cost comes from intervention_parts."""

    __tablename__ = "interventions"
    __table_args__ = (
        tenant_key(),
        tenant_fk("work_order_id", "work_orders"),
        tenant_fk("performed_by_membership_id", "company_memberships"),
        Index("ix_interventions_company_id_work_order_id", "company_id", "work_order_id"),
        Index("ix_interventions_company_id_performed_by", "company_id", "performed_by_membership_id"),
        CheckConstraint("length(btrim(work_performed)) > 0", name="work_performed_not_blank"),
        CheckConstraint("labor_minutes IS NULL OR labor_minutes >= 0", name="labor_minutes_non_negative"),
        CheckConstraint("labor_cost >= 0", name="labor_cost_non_negative"),
        CheckConstraint("other_cost >= 0", name="other_cost_non_negative"),
        CheckConstraint(
            "completed_at IS NULL OR completed_at >= started_at", name="completed_after_started"
        ),
    )

    work_order_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    performed_by_membership_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    work_performed: Mapped[str] = mapped_column(Text, nullable=False)
    failure_symptoms: Mapped[str | None] = mapped_column(Text)
    root_cause: Mapped[str | None] = mapped_column(Text)
    labor_minutes: Mapped[int | None] = mapped_column(Integer)
    labor_cost: Mapped[Decimal] = mapped_column(MONEY, nullable=False, server_default="0")
    other_cost: Mapped[Decimal] = mapped_column(MONEY, nullable=False, server_default="0")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    work_order: Mapped[WorkOrder] = relationship(
        back_populates="interventions",
        primaryjoin="WorkOrder.id == foreign(Intervention.work_order_id)",
    )
    parts: Mapped[list[InterventionPart]] = relationship(
        primaryjoin="Intervention.id == foreign(InterventionPart.intervention_id)",
        viewonly=True,
    )


class EquipmentDowntimeEvent(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """An interval during which equipment was not available. ``ended_at`` NULL = ongoing.
    An exclusion constraint (raw SQL in migration 0005) forbids overlapping intervals per
    equipment so downtime is never double counted in availability."""

    __tablename__ = "equipment_downtime_events"
    __table_args__ = (
        tenant_key(),
        tenant_fk("equipment_id", "equipment"),
        tenant_fk("work_order_id", "work_orders"),
        tenant_fk("recorded_by_membership_id", "company_memberships"),
        Index("ix_equipment_downtime_events_equipment", "company_id", "equipment_id", "started_at"),
        CheckConstraint("ended_at IS NULL OR ended_at > started_at", name="ended_after_started"),
    )

    equipment_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    work_order_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_planned: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    reason: Mapped[str | None] = mapped_column(Text)
    recorded_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
