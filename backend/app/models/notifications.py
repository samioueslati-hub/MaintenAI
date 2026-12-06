"""In-app notifications and the audit log."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, Index, String, Text, Uuid, text
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import (
    Base,
    CreatedAtMixin,
    TenantMixin,
    UUIDPrimaryKeyMixin,
    enum_check,
    tenant_fk,
)


class NotificationType(StrEnum):
    MAINTENANCE_REQUEST_CREATED = "maintenance_request_created"
    WORK_ORDER_ASSIGNED = "work_order_assigned"
    PREVENTIVE_MAINTENANCE_DUE = "preventive_maintenance_due"
    PREVENTIVE_MAINTENANCE_OVERDUE = "preventive_maintenance_overdue"
    WORK_ORDER_COMPLETED = "work_order_completed"
    LOW_STOCK = "low_stock"
    ANOMALY_ALERT = "anomaly_alert"


class Notification(UUIDPrimaryKeyMixin, TenantMixin, CreatedAtMixin, Base):
    """Recipient-private: RLS shows a notification only to its recipient membership.
    Created through app.create_notification() (which validates the recipient belongs to
    the current company); the recipient may only set ``read_at``."""

    __tablename__ = "notifications"
    __table_args__ = (
        tenant_fk("membership_id", "company_memberships", ondelete="CASCADE"),
        Index("ix_notifications_recipient", "company_id", "membership_id", "created_at"),
        Index(
            "ix_notifications_unread",
            "company_id",
            "membership_id",
            postgresql_where=text("read_at IS NULL"),
        ),
        enum_check("type", NotificationType),
        CheckConstraint("length(btrim(title)) > 0", name="title_not_blank"),
        CheckConstraint("(entity_type IS NULL) = (entity_id IS NULL)", name="entity_link_pair"),
    )

    membership_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    type: Mapped[str] = mapped_column(String(50), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    message: Mapped[str | None] = mapped_column(Text)
    entity_type: Mapped[str | None] = mapped_column(String(50))
    entity_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditLog(UUIDPrimaryKeyMixin, TenantMixin, CreatedAtMixin, Base):
    """Append-only. Written through app.record_audit_event(), which takes the actor from
    the verified session context (it cannot be forged by the caller). Readable only by
    members holding ``audit.view``."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        tenant_fk("actor_membership_id", "company_memberships"),
        Index("ix_audit_logs_entity", "company_id", "entity_type", "entity_id"),
        Index("ix_audit_logs_company_id_created_at", "company_id", text("created_at DESC")),
        CheckConstraint("action ~ '^[a-z_]+(\\.[a-z_]+)+$'", name="action_format"),
    )

    actor_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    changes: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    ip_address: Mapped[str | None] = mapped_column(INET)
