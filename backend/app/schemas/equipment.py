"""Equipment, departments, categories and documents."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Criticality = Literal["low", "medium", "high", "critical"]
EquipmentStatus = Literal["operational", "maintenance", "out_of_service"]
DocumentType = Literal["manual", "datasheet", "certificate", "drawing", "photo", "other"]


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _require_any(model: BaseModel, required: tuple[str, ...] = ()) -> None:
    if not model.model_fields_set:
        raise ValueError("at least one field must be provided")
    for name in required:
        if name in model.model_fields_set and getattr(model, name) is None:
            raise ValueError(f"{name} cannot be null")


# ------------------------------------------------------------------------ departments / categories


class GroupCreate(_Input):
    name: str = Field(min_length=1, max_length=150)
    description: str | None = Field(default=None, max_length=2000)


class GroupUpdate(_Input):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    description: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _check(self) -> GroupUpdate:
        _require_any(self, ("name",))
        return self


class GroupRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str | None
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime


class GroupWithCount(GroupRead):
    equipment_count: int = Field(description="Non-archived equipment in this group.")


class GroupSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    archived: bool = False


# ------------------------------------------------------------------------ equipment


class EquipmentCreate(_Input):
    asset_code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9._/-]*$",
                            description="Company-unique code (case-insensitive), e.g. CNC-01.")
    name: str = Field(min_length=1, max_length=200)
    department_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    manufacturer: str | None = Field(default=None, max_length=150)
    model: str | None = Field(default=None, max_length=150)
    serial_number: str | None = Field(default=None, max_length=150)
    location: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    criticality: Criticality = "medium"
    status: EquipmentStatus = "operational"
    installation_date: date | None = None

    @model_validator(mode="after")
    def _date(self) -> EquipmentCreate:
        if self.installation_date and self.installation_date > date.today():
            raise ValueError("installation_date cannot be in the future")
        return self


class EquipmentUpdate(_Input):
    asset_code: str | None = Field(default=None, min_length=1, max_length=64,
                                   pattern=r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
    name: str | None = Field(default=None, min_length=1, max_length=200)
    department_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    manufacturer: str | None = Field(default=None, max_length=150)
    model: str | None = Field(default=None, max_length=150)
    serial_number: str | None = Field(default=None, max_length=150)
    location: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    criticality: Criticality | None = None
    status: EquipmentStatus | None = None
    installation_date: date | None = None

    @model_validator(mode="after")
    def _check(self) -> EquipmentUpdate:
        _require_any(self, ("asset_code", "name", "criticality", "status"))
        if self.installation_date and self.installation_date > date.today():
            raise ValueError("installation_date cannot be in the future")
        return self


class EquipmentRead(BaseModel):
    id: uuid.UUID
    asset_code: str
    name: str
    department: GroupSummary | None
    category: GroupSummary | None
    manufacturer: str | None
    model: str | None
    serial_number: str | None
    location: str | None
    description: str | None
    criticality: Criticality
    status: EquipmentStatus
    installation_date: date | None
    qr_token: str = Field(description="Opaque token encoded in the equipment's QR code.")
    archived_at: datetime | None
    document_count: int
    created_at: datetime
    updated_at: datetime


# ------------------------------------------------------------------------ documents


class DocumentRead(BaseModel):
    id: uuid.UUID
    equipment_id: uuid.UUID
    file_name: str
    content_type: str | None
    size_bytes: int | None
    document_type: DocumentType
    uploaded_by_membership_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class DocumentUpdate(_Input):
    file_name: str | None = Field(default=None, min_length=1, max_length=255)
    document_type: DocumentType | None = None

    @model_validator(mode="after")
    def _check(self) -> DocumentUpdate:
        _require_any(self, ("file_name", "document_type"))
        return self
