"""Equipment downtime events (feed availability / MTBF)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field, model_validator

from app.schemas.equipment import _Input, _require_any
from app.schemas.maintenance import PersonRef


class DowntimeCreate(_Input):
    started_at: datetime
    ended_at: datetime | None = Field(default=None, description="Omit while the equipment is still down.")
    is_planned: bool = Field(default=False, description="Planned stop (e.g. preventive maintenance).")
    reason: str | None = Field(default=None, max_length=2000)
    work_order_id: uuid.UUID | None = Field(default=None, description="A work order on the same equipment.")

    @model_validator(mode="after")
    def _check(self) -> DowntimeCreate:
        if self.ended_at is not None and self.ended_at <= self.started_at:
            raise ValueError("ended_at must be after started_at")
        return self


class DowntimeUpdate(_Input):
    started_at: datetime | None = None
    ended_at: datetime | None = Field(default=None, description="Set to end an ongoing event.")
    is_planned: bool | None = None
    reason: str | None = Field(default=None, max_length=2000)
    work_order_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _check(self) -> DowntimeUpdate:
        _require_any(self, ("started_at", "is_planned"))
        return self


class DowntimeRead(BaseModel):
    id: uuid.UUID
    equipment_id: uuid.UUID
    work_order_id: uuid.UUID | None
    started_at: datetime
    ended_at: datetime | None
    is_ongoing: bool
    duration_minutes: int = Field(description="Up to now while ongoing.")
    is_planned: bool
    reason: str | None
    recorded_by: PersonRef | None
    created_at: datetime
    updated_at: datetime
