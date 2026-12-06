"""IoT data model (V1.5 preparation). Tables only - no ingestion endpoint exists yet.

A measurement references its sensor *and* device through the composite key
(company_id, device_id, sensor_id) -> sensors(company_id, device_id, id), so a measurement
can only ever be attached to a sensor that is registered on that device, in that company.
The equipment is reached through the device (no denormalised equipment_id to drift).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import (
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    enum_check,
    tenant_fk,
    tenant_key,
)

MEASURE = Numeric(14, 4)


class DeviceType(StrEnum):
    ESP32_GATEWAY = "esp32_gateway"
    STM32_GATEWAY = "stm32_gateway"
    INDUSTRIAL_GATEWAY = "industrial_gateway"
    OTHER = "other"


class DeviceStatus(StrEnum):
    PROVISIONED = "provisioned"
    ACTIVE = "active"
    INACTIVE = "inactive"
    REVOKED = "revoked"


class SensorType(StrEnum):
    TEMPERATURE = "temperature"
    VIBRATION = "vibration"
    OPERATING_STATUS = "operating_status"
    OPERATING_HOURS = "operating_hours"
    OTHER = "other"


class AlertSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class AlertStatus(StrEnum):
    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"


class IoTDevice(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """A gateway. ``credential_hash`` stores only a hash of the device-specific secret."""

    __tablename__ = "iot_devices"
    __table_args__ = (
        tenant_key(),
        tenant_fk("equipment_id", "equipment"),
        Index("uq_iot_devices_company_id_name_lower", "company_id", text("lower(device_name)"), unique=True),
        Index("ix_iot_devices_company_id_equipment_id", "company_id", "equipment_id"),
        enum_check("device_type", DeviceType),
        enum_check("status", DeviceStatus),
        CheckConstraint("length(btrim(device_name)) > 0", name="device_name_not_blank"),
    )

    equipment_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    device_name: Mapped[str] = mapped_column(String(100), nullable=False)
    device_type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, server_default="provisioned")
    credential_hash: Mapped[str | None] = mapped_column(String(255))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Sensor(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "sensors"
    __table_args__ = (
        tenant_key(),
        UniqueConstraint("company_id", "device_id", "id"),
        UniqueConstraint("device_id", "name"),
        tenant_fk("device_id", "iot_devices"),
        enum_check("sensor_type", SensorType),
        CheckConstraint(
            "threshold_min IS NULL OR threshold_max IS NULL OR threshold_min <= threshold_max",
            name="threshold_range_valid",
        ),
        CheckConstraint("length(btrim(name)) > 0", name="name_not_blank"),
    )

    device_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    sensor_type: Mapped[str] = mapped_column(String(32), nullable=False)
    unit: Mapped[str] = mapped_column(String(20), nullable=False)
    threshold_min: Mapped[Decimal | None] = mapped_column(MEASURE)
    threshold_max: Mapped[Decimal | None] = mapped_column(MEASURE)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))


class SensorMeasurement(UUIDPrimaryKeyMixin, TenantMixin, Base):
    __tablename__ = "sensor_measurements"
    __table_args__ = (
        tenant_fk(
            "sensor_id",
            "sensors",
            local_columns=["company_id", "device_id", "sensor_id"],
            target_columns=["company_id", "device_id", "id"],
        ),
        Index("ix_sensor_measurements_sensor_time", "sensor_id", text("measured_at DESC")),
        Index("ix_sensor_measurements_company_id_measured_at", "company_id", "measured_at"),
    )

    device_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    sensor_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    value: Mapped[Decimal] = mapped_column(MEASURE, nullable=False)
    measured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    is_valid: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))


class AnomalyAlert(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """A *detected condition*, not a confirmed failure. Confirmation happens when a work
    order is raised for it (``work_order_id``)."""

    __tablename__ = "anomaly_alerts"
    __table_args__ = (
        tenant_key(),
        tenant_fk("equipment_id", "equipment"),
        tenant_fk("sensor_id", "sensors"),
        tenant_fk("work_order_id", "work_orders"),
        tenant_fk("acknowledged_by_membership_id", "company_memberships"),
        Index("ix_anomaly_alerts_equipment", "company_id", "equipment_id", "detected_at"),
        Index(
            "ix_anomaly_alerts_open",
            "company_id",
            "detected_at",
            postgresql_where=text("status = 'open'"),
        ),
        enum_check("severity", AlertSeverity),
        enum_check("status", AlertStatus),
        CheckConstraint("length(btrim(title)) > 0", name="title_not_blank"),
        CheckConstraint(
            "(acknowledged_at IS NULL) = (acknowledged_by_membership_id IS NULL)",
            name="acknowledgement_pair",
        ),
        CheckConstraint(
            "status = 'open' OR acknowledged_at IS NOT NULL OR status = 'dismissed'",
            name="non_open_is_acknowledged",
        ),
    )

    equipment_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    sensor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    work_order_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    severity: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, server_default="open")
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    evidence: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    recommended_action: Mapped[str | None] = mapped_column(Text)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
