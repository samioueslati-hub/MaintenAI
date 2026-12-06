"""Departments, equipment categories, equipment and equipment documents."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    Index,
    String,
    Text,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import (
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    enum_check,
    tenant_fk,
    tenant_key,
)

if TYPE_CHECKING:
    from app.models.work_orders import WorkOrder


class Criticality(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class EquipmentStatus(StrEnum):
    OPERATIONAL = "operational"
    MAINTENANCE = "maintenance"
    OUT_OF_SERVICE = "out_of_service"


class DocumentType(StrEnum):
    MANUAL = "manual"
    DATASHEET = "datasheet"
    CERTIFICATE = "certificate"
    DRAWING = "drawing"
    PHOTO = "photo"
    OTHER = "other"


class Department(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "departments"
    __table_args__ = (
        tenant_key(),
        Index(
            "uq_departments_active_name",
            "company_id",
            text("lower(name)"),
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        CheckConstraint("length(btrim(name)) > 0", name="name_not_blank"),
    )

    name: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EquipmentCategory(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "equipment_categories"
    __table_args__ = (
        tenant_key(),
        Index(
            "uq_equipment_categories_active_name",
            "company_id",
            text("lower(name)"),
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        CheckConstraint("length(btrim(name)) > 0", name="name_not_blank"),
    )

    name: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Equipment(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """An industrial asset. Never hard-deleted once referenced (FKs are RESTRICT);
    retired with ``archived_at``. ``qr_token`` is an opaque random value - it carries no
    company information and resolving it still requires an authenticated tenant session."""

    __tablename__ = "equipment"
    __table_args__ = (
        tenant_key(),
        tenant_fk("department_id", "departments"),
        tenant_fk("category_id", "equipment_categories"),
        Index("uq_equipment_company_id_asset_code_lower", "company_id", text("lower(asset_code)"), unique=True),
        Index("ix_equipment_company_id_status", "company_id", "status"),
        Index("ix_equipment_company_id_department_id", "company_id", "department_id"),
        Index("ix_equipment_company_id_category_id", "company_id", "category_id"),
        enum_check("criticality", Criticality),
        enum_check("status", EquipmentStatus),
        CheckConstraint("length(btrim(asset_code)) > 0", name="asset_code_not_blank"),
        CheckConstraint("length(btrim(name)) > 0", name="name_not_blank"),
        CheckConstraint("length(qr_token) >= 32", name="qr_token_length"),
    )

    department_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    category_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    asset_code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    manufacturer: Mapped[str | None] = mapped_column(String(150))
    model: Mapped[str | None] = mapped_column(String(150))
    serial_number: Mapped[str | None] = mapped_column(String(150))
    location: Mapped[str | None] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    image_storage_key: Mapped[str | None] = mapped_column(String(512))
    criticality: Mapped[str] = mapped_column(String(32), nullable=False, server_default="medium")
    status: Mapped[str] = mapped_column(String(32), nullable=False, server_default="operational")
    installation_date: Mapped[date | None] = mapped_column(Date)
    qr_token: Mapped[str] = mapped_column(
        String(64), nullable=False, unique=True, server_default=text("app.new_opaque_token()")
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    department: Mapped[Department | None] = relationship(
        primaryjoin="Department.id == foreign(Equipment.department_id)"
    )
    category: Mapped[EquipmentCategory | None] = relationship(
        primaryjoin="EquipmentCategory.id == foreign(Equipment.category_id)"
    )
    work_orders: Mapped[list[WorkOrder]] = relationship(
        back_populates="equipment",
        primaryjoin="Equipment.id == foreign(WorkOrder.equipment_id)",
        order_by="WorkOrder.created_at",
    )


class EquipmentDocument(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """Metadata for a file in S3-compatible storage (bytes are never stored in PG)."""

    __tablename__ = "equipment_documents"
    __table_args__ = (
        tenant_key(),
        tenant_fk("equipment_id", "equipment"),
        tenant_fk("uploaded_by_membership_id", "company_memberships"),
        Index("ix_equipment_documents_company_id_equipment_id", "company_id", "equipment_id"),
        enum_check("document_type", DocumentType),
        CheckConstraint("size_bytes IS NULL OR size_bytes >= 0", name="size_non_negative"),
        CheckConstraint("length(btrim(file_name)) > 0", name="file_name_not_blank"),
    )

    equipment_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    content_type: Mapped[str | None] = mapped_column(String(127))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    document_type: Mapped[str] = mapped_column(String(32), nullable=False, server_default="other")
    uploaded_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
