"""Spare parts, parts consumed by interventions, and the inventory ledger.

Invariant: ``spare_parts.quantity_on_hand`` changes ONLY through rows inserted into
``inventory_transactions``. This is enforced in the database:

* the application role has no INSERT/UPDATE privilege on ``quantity_on_hand``;
* trigger ``app.trg_inventory_transaction_apply`` (SECURITY DEFINER) applies each ledger
  row with one atomic ``UPDATE ... RETURNING`` (row lock => safe under concurrency) and
  stores ``balance_after``;
* ``CHECK (allow_negative_stock OR quantity_on_hand >= 0)`` rejects overdraws;
* inserting into ``intervention_parts`` automatically writes the matching
  ``consumption`` ledger row (trigger ``app.trg_intervention_part_consume``).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    FetchedValue,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Uuid,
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

MONEY = Numeric(12, 2)


class InventoryTransactionType(StrEnum):
    OPENING_BALANCE = "opening_balance"
    RECEIPT = "receipt"
    CONSUMPTION = "consumption"
    RETURN = "return"
    ADJUSTMENT = "adjustment"


class SparePart(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "spare_parts"
    __table_args__ = (
        tenant_key(),
        Index("uq_spare_parts_company_id_part_number_lower", "company_id", text("lower(part_number)"), unique=True),
        Index(
            "ix_spare_parts_low_stock",
            "company_id",
            postgresql_where=text("archived_at IS NULL AND quantity_on_hand <= minimum_stock"),
        ),
        CheckConstraint(
            "allow_negative_stock OR quantity_on_hand >= 0", name="stock_not_negative"
        ),
        CheckConstraint("minimum_stock >= 0", name="minimum_stock_non_negative"),
        CheckConstraint("unit_cost >= 0", name="unit_cost_non_negative"),
        CheckConstraint("length(btrim(part_number)) > 0", name="part_number_not_blank"),
        CheckConstraint("length(btrim(name)) > 0", name="name_not_blank"),
    )

    part_number: Mapped[str] = mapped_column(String(100), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    # Maintained by the ledger trigger only; FetchedValue => ORM never writes it.
    quantity_on_hand: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0", server_onupdate=FetchedValue()
    )
    minimum_stock: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    unit_cost: Mapped[Decimal] = mapped_column(MONEY, nullable=False, server_default="0")
    storage_location: Mapped[str | None] = mapped_column(String(150))
    # Only an authorised administrator should enable this (FR-10).
    allow_negative_stock: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    transactions: Mapped[list[InventoryTransaction]] = relationship(
        primaryjoin="SparePart.id == foreign(InventoryTransaction.spare_part_id)",
        order_by="InventoryTransaction.created_at",
        viewonly=True,
    )


class InterventionPart(UUIDPrimaryKeyMixin, TenantMixin, CreatedAtMixin, Base):
    """Parts consumed by an intervention. Insert-only for the application; corrections
    are made with ``return``/``adjustment`` ledger entries, never by editing history."""

    __tablename__ = "intervention_parts"
    __table_args__ = (
        tenant_key(),
        tenant_fk("intervention_id", "interventions"),
        tenant_fk("spare_part_id", "spare_parts"),
        Index("ix_intervention_parts_company_id_intervention_id", "company_id", "intervention_id"),
        Index("ix_intervention_parts_company_id_spare_part_id", "company_id", "spare_part_id"),
        CheckConstraint("quantity_used > 0", name="quantity_positive"),
        CheckConstraint("unit_cost_snapshot >= 0", name="unit_cost_non_negative"),
    )

    intervention_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    spare_part_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    quantity_used: Mapped[int] = mapped_column(Integer, nullable=False)
    # Filled from spare_parts.unit_cost by trigger when not supplied.
    unit_cost_snapshot: Mapped[Decimal] = mapped_column(
        MONEY, nullable=False, server_default=FetchedValue()
    )


class InventoryTransaction(UUIDPrimaryKeyMixin, TenantMixin, CreatedAtMixin, Base):
    """Append-only stock ledger."""

    __tablename__ = "inventory_transactions"
    __table_args__ = (
        tenant_key(),
        tenant_fk("spare_part_id", "spare_parts"),
        tenant_fk("work_order_id", "work_orders"),
        tenant_fk("intervention_part_id", "intervention_parts"),
        tenant_fk("created_by_membership_id", "company_memberships"),
        Index(
            "uq_inventory_transactions_intervention_part_id",
            "intervention_part_id",
            unique=True,
            postgresql_where=text("intervention_part_id IS NOT NULL"),
        ),
        Index("ix_inventory_transactions_spare_part", "company_id", "spare_part_id", "created_at"),
        Index(
            "ix_inventory_transactions_work_order",
            "company_id",
            "work_order_id",
            postgresql_where=text("work_order_id IS NOT NULL"),
        ),
        enum_check("transaction_type", InventoryTransactionType),
        CheckConstraint("quantity_change <> 0", name="quantity_non_zero"),
        CheckConstraint(
            "(transaction_type IN ('opening_balance', 'receipt', 'return') AND quantity_change > 0) "
            "OR (transaction_type = 'consumption' AND quantity_change < 0) "
            "OR transaction_type = 'adjustment'",
            name="quantity_sign_matches_type",
        ),
        CheckConstraint(
            "transaction_type <> 'consumption' "
            "OR work_order_id IS NOT NULL OR intervention_part_id IS NOT NULL",
            name="consumption_is_linked",
        ),
        CheckConstraint("unit_cost IS NULL OR unit_cost >= 0", name="unit_cost_non_negative"),
    )

    spare_part_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    work_order_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    intervention_part_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    transaction_type: Mapped[str] = mapped_column(String(32), nullable=False)
    quantity_change: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_cost: Mapped[Decimal | None] = mapped_column(MONEY)
    # Stock level after this entry, set by the ledger trigger.
    balance_after: Mapped[int] = mapped_column(Integer, nullable=False, server_default=FetchedValue())
    note: Mapped[str | None] = mapped_column(Text)
    created_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
