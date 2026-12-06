"""Spare parts, the stock ledger and parts used on interventions."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

from app.schemas.equipment import _Input, _require_any
from app.schemas.maintenance import PersonRef

Money = Annotated[Decimal, Field(ge=0, le=Decimal("9999999999.99"), max_digits=12, decimal_places=2)]
Quantity = Annotated[int, Field(ge=1, le=1_000_000)]
ManualType = Literal["opening_balance", "receipt", "return", "adjustment"]
TransactionType = Literal["opening_balance", "receipt", "consumption", "return", "adjustment"]


class SparePartCreate(_Input):
    part_number: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9][A-Za-z0-9._/ -]*$",
                             description="Company-unique (case-insensitive).")
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10_000)
    minimum_stock: int = Field(default=0, ge=0, le=1_000_000)
    unit_cost: Money = Decimal(0)
    storage_location: str | None = Field(default=None, max_length=150)
    allow_negative_stock: bool = Field(default=False, description="Requires `company.manage`.")
    opening_quantity: int = Field(default=0, ge=0, le=1_000_000,
                                  description="Initial stock (an opening_balance ledger entry). "
                                              "Requires `inventory.transact` when > 0.")


class SparePartUpdate(_Input):
    """Stock is never edited here: use ledger transactions."""

    part_number: str | None = Field(default=None, min_length=1, max_length=100,
                                    pattern=r"^[A-Za-z0-9][A-Za-z0-9._/ -]*$")
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10_000)
    minimum_stock: int | None = Field(default=None, ge=0, le=1_000_000)
    unit_cost: Money | None = None
    storage_location: str | None = Field(default=None, max_length=150)
    allow_negative_stock: bool | None = Field(default=None, description="Requires `company.manage`.")

    @model_validator(mode="after")
    def _check(self) -> SparePartUpdate:
        _require_any(self, ("part_number", "name", "minimum_stock", "unit_cost", "allow_negative_stock"))
        return self


class SparePartRead(BaseModel):
    id: uuid.UUID
    part_number: str
    name: str
    description: str | None
    quantity_on_hand: int
    minimum_stock: int
    is_low_stock: bool = Field(description="Active part at or below its minimum stock.")
    unit_cost: Decimal
    stock_value: Decimal
    storage_location: str | None
    allow_negative_stock: bool
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime


class TransactionCreate(_Input):
    """Manual stock movement. Consumption is recorded through intervention parts."""

    transaction_type: ManualType
    quantity: int = Field(ge=-1_000_000, le=1_000_000, description="Positive, except for adjustments "
                          "(signed: + found, - lost/damaged).")
    unit_cost: Money | None = Field(default=None, description="Purchase cost of a receipt.")
    update_unit_cost: bool = Field(default=False, description="Receipts: make unit_cost the part's cost.")
    work_order_id: uuid.UUID | None = Field(default=None, description="Returns: the work order the parts "
                                            "come back from.")
    note: str | None = Field(default=None, max_length=2000, description="Required for adjustments.")

    @model_validator(mode="after")
    def _check(self) -> TransactionCreate:
        if self.quantity == 0:
            raise ValueError("quantity cannot be 0")
        if self.transaction_type != "adjustment" and self.quantity < 0:
            raise ValueError("quantity must be positive (use an adjustment to remove stock)")
        if self.transaction_type == "adjustment" and not self.note:
            raise ValueError("note (the reason) is required for adjustments")
        if self.work_order_id is not None and self.transaction_type != "return":
            raise ValueError("work_order_id is only allowed on returns")
        if self.update_unit_cost and (self.transaction_type != "receipt" or self.unit_cost is None):
            raise ValueError("update_unit_cost needs a receipt with unit_cost")
        return self


class TransactionRead(BaseModel):
    id: uuid.UUID
    spare_part_id: uuid.UUID
    transaction_type: TransactionType
    quantity_change: int
    balance_after: int
    unit_cost: Decimal | None
    work_order_id: uuid.UUID | None
    intervention_part_id: uuid.UUID | None
    note: str | None
    created_by: PersonRef | None
    created_at: datetime


class PartUseCreate(_Input):
    spare_part_id: uuid.UUID
    quantity: Quantity


class PartUseRead(BaseModel):
    id: uuid.UUID
    intervention_id: uuid.UUID
    spare_part_id: uuid.UUID
    part_number: str
    name: str
    quantity_used: int
    unit_cost_snapshot: Decimal
    total_cost: Decimal
    created_at: datetime
