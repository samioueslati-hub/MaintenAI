"""Spare parts, the stock ledger and parts used on interventions.

Stock (``spare_parts.quantity_on_hand``) changes only through ledger rows in
``inventory_transactions``; the database enforces it (no privilege on the column, a
SECURITY DEFINER trigger applies each row atomically, and a CHECK forbids negative stock
unless the part allows it). This service adds the business rules:

* manual movements (``inventory.transact``): opening balance (only for a part without any
  movement), receipt, return (optionally from a work order), signed adjustment (reason
  required). Consumption is recorded only by using parts on an intervention;
* parts used on an intervention (``intervention.record`` + the right to work on the work
  order, which must be in progress or on hold) write the consumption row by trigger, at
  the part's unit cost at that moment (snapshot);
* the part row is locked before each movement, so the stock check and the movement see the
  same value; overdraws are refused with ``409 insufficient_stock`` (the CHECK constraint
  is the backstop);
* allowing negative stock on a part requires ``company.manage`` (an administrator);
* crossing the minimum stock notifies ``spare_part.manage`` holders (``low_stock``)."""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotFound
from app.db.tenant import TenantContext
from app.models import InterventionPart, InventoryTransaction, SparePart
from app.repositories import audit, people
from app.repositories import inventory as repo
from app.repositories import work_orders as wo_repo
from app.schemas.common import Page, PageParams
from app.schemas.inventory import (
    PartUseCreate,
    PartUseRead,
    SparePartCreate,
    SparePartRead,
    SparePartUpdate,
    TransactionCreate,
    TransactionRead,
)
from app.services import work_order_service as wo
from app.services.maintenance_common import person


class SparePartNotFound(NotFound):
    code = "spare_part_not_found"
    detail = "The spare part was not found in this company."


class SparePartArchived(Conflict):
    code = "spare_part_archived"
    detail = "The spare part is archived; restore it first."


class InsufficientStock(Conflict):
    code = "insufficient_stock"

    def __init__(self, part: SparePart, requested: int) -> None:
        super().__init__(f"Only {part.quantity_on_hand} of {part.part_number} in stock ({requested} requested).")


# ------------------------------------------------------------------------ helpers


def _load(db: Session, part_id: uuid.UUID, *, for_update: bool = False) -> SparePart:
    part = repo.get(db, part_id, for_update=for_update)
    if part is None:
        raise SparePartNotFound()
    return part


def _active(db: Session, part_id: uuid.UUID) -> SparePart:
    part = _load(db, part_id, for_update=True)
    if part.archived_at is not None:
        raise SparePartArchived()
    return part


def read(part: SparePart) -> SparePartRead:
    return SparePartRead(
        id=part.id, part_number=part.part_number, name=part.name, description=part.description,
        quantity_on_hand=part.quantity_on_hand, minimum_stock=part.minimum_stock,
        is_low_stock=part.archived_at is None and part.quantity_on_hand <= part.minimum_stock,
        unit_cost=part.unit_cost, stock_value=(part.unit_cost * max(part.quantity_on_hand, 0)).quantize(Decimal("0.01")),
        storage_location=part.storage_location, allow_negative_stock=part.allow_negative_stock,
        archived_at=part.archived_at, created_at=part.created_at, updated_at=part.updated_at)


def _check_stock(part: SparePart, change: int) -> None:
    if change < 0 and not part.allow_negative_stock and part.quantity_on_hand + change < 0:
        raise InsufficientStock(part, -change)


def _after_movement(db: Session, ctx: TenantContext, part: SparePart, before: int) -> None:
    db.refresh(part)  # quantity_on_hand was changed by the ledger trigger
    if part.quantity_on_hand <= part.minimum_stock < before:
        for manager in set(people.holders_of(db, "spare_part.manage")) - {ctx.membership_id}:
            people.notify(db, manager, "low_stock", f"Low stock: {part.part_number} ({part.quantity_on_hand} left)",
                          f"{part.name} is at or below its minimum stock of {part.minimum_stock}.",
                          "spare_part", part.id)


def _post(db: Session, ctx: TenantContext, part: SparePart, *, kind: str, change: int, unit_cost: Decimal | None = None,
          work_order_id: uuid.UUID | None = None, note: str | None = None) -> InventoryTransaction:
    """Writes one ledger row for a part locked FOR UPDATE by the caller."""
    _check_stock(part, change)
    before = part.quantity_on_hand
    entry = InventoryTransaction(spare_part_id=part.id, transaction_type=kind, quantity_change=change,
                                 unit_cost=unit_cost, work_order_id=work_order_id, note=note,
                                 created_by_membership_id=ctx.membership_id)
    db.add(entry)
    db.flush()
    db.refresh(entry)
    _after_movement(db, ctx, part, before)
    return entry


def _transaction_reads(db: Session, rows: list[InventoryTransaction]) -> list[TransactionRead]:
    names = people.names(db, (t.created_by_membership_id for t in rows))
    return [TransactionRead(
        id=t.id, spare_part_id=t.spare_part_id, transaction_type=t.transaction_type,
        quantity_change=t.quantity_change, balance_after=t.balance_after, unit_cost=t.unit_cost,
        work_order_id=t.work_order_id, intervention_part_id=t.intervention_part_id, note=t.note,
        created_by=person(names, t.created_by_membership_id), created_at=t.created_at) for t in rows]


# ------------------------------------------------------------------------ spare parts


def list_parts(db: Session, *, page: PageParams, search: str | None, low_stock: bool,
               include_archived: bool) -> Page[SparePartRead]:
    rows, total = repo.page(db, search=search, low_stock=low_stock, include_archived=include_archived,
                            limit=page.limit, offset=page.offset)
    return Page[SparePartRead](items=[read(p) for p in rows], total=total, limit=page.limit, offset=page.offset)


def get_part(db: Session, part_id: uuid.UUID) -> SparePartRead:
    return read(_load(db, part_id))


def create_part(db: Session, ctx: TenantContext, data: SparePartCreate, ip: str | None) -> SparePartRead:
    if data.allow_negative_stock:
        ctx.require("company.manage")
    if data.opening_quantity:
        ctx.require("inventory.transact")
    part = SparePart(part_number=data.part_number, name=data.name, description=data.description,
                     minimum_stock=data.minimum_stock, unit_cost=data.unit_cost,
                     storage_location=data.storage_location, allow_negative_stock=data.allow_negative_stock)
    db.add(part)
    db.flush()  # part number clash -> 409 part_number_taken
    db.refresh(part)
    audit.record(db, action="spare_part.created", entity_type="spare_part", entity_id=part.id,
                 changes={"part_number": part.part_number, "name": part.name, "unit_cost": part.unit_cost,
                          "opening_quantity": data.opening_quantity}, ip_address=ip)
    if data.opening_quantity:
        part = _load(db, part.id, for_update=True)
        _post(db, ctx, part, kind="opening_balance", change=data.opening_quantity, unit_cost=data.unit_cost,
              note="Opening balance")
    return read(part)


def update_part(db: Session, ctx: TenantContext, part_id: uuid.UUID, data: SparePartUpdate,
                ip: str | None) -> SparePartRead:
    part = _load(db, part_id, for_update=True)
    if part.archived_at is not None:
        raise SparePartArchived()
    fields = data.model_fields_set
    if "allow_negative_stock" in fields and data.allow_negative_stock != part.allow_negative_stock:
        ctx.require("company.manage")
        if not data.allow_negative_stock and part.quantity_on_hand < 0:
            raise Conflict("The part has negative stock; bring it back to zero or more first.",
                           code="negative_stock_present")
    changes = {}
    for field in fields:
        value = getattr(data, field)
        if getattr(part, field) != value:
            changes[field] = {"from": getattr(part, field), "to": value}
            setattr(part, field, value)
    if changes:
        db.flush()
        db.refresh(part)
        audit.record(db, action="spare_part.updated", entity_type="spare_part", entity_id=part.id,
                     changes=changes, ip_address=ip)
    return read(part)


def set_archived(db: Session, part_id: uuid.UUID, archived: bool, ip: str | None) -> SparePartRead:
    part = _load(db, part_id, for_update=True)
    if (part.archived_at is not None) == archived:
        raise Conflict(f"The spare part is {'already' if archived else 'not'} archived.",
                       code="spare_part_archived" if archived else "spare_part_not_archived")
    part.archived_at = wo_repo.db_now(db) if archived else None
    db.flush()
    db.refresh(part)
    audit.record(db, action=f"spare_part.{'archived' if archived else 'restored'}", entity_type="spare_part",
                 entity_id=part.id, changes={"quantity_on_hand": part.quantity_on_hand}, ip_address=ip)
    return read(part)


# ------------------------------------------------------------------------ ledger


def list_transactions(db: Session, part_id: uuid.UUID, *, page: PageParams) -> Page[TransactionRead]:
    _load(db, part_id)
    rows, total = repo.transactions(db, part_id, limit=page.limit, offset=page.offset)
    return Page[TransactionRead](items=_transaction_reads(db, rows), total=total, limit=page.limit,
                                 offset=page.offset)


def record_transaction(db: Session, ctx: TenantContext, part_id: uuid.UUID, data: TransactionCreate,
                       ip: str | None) -> TransactionRead:
    part = _active(db, part_id)
    if data.transaction_type == "opening_balance" and repo.has_transactions(db, part.id):
        raise Conflict("The part already has stock movements; use a receipt or an adjustment.",
                       code="opening_balance_exists")
    if data.work_order_id is not None:
        wo.load(db, data.work_order_id)  # 404 if not in this company
    if data.update_unit_cost:
        part.unit_cost = data.unit_cost
    entry = _post(db, ctx, part, kind=data.transaction_type, change=data.quantity, unit_cost=data.unit_cost,
                  work_order_id=data.work_order_id, note=data.note)
    audit.record(db, action=f"inventory.{data.transaction_type}", entity_type="spare_part", entity_id=part.id,
                 changes={"quantity_change": data.quantity, "balance_after": entry.balance_after,
                          "unit_cost": data.unit_cost, "work_order_id": data.work_order_id,
                          "unit_cost_updated": data.update_unit_cost}, ip_address=ip)
    return _transaction_reads(db, [entry])[0]


# ------------------------------------------------------------------------ parts used on interventions


def _part_use_reads(rows: list[tuple[InterventionPart, SparePart]]) -> list[PartUseRead]:
    return [PartUseRead(id=u.id, intervention_id=u.intervention_id, spare_part_id=p.id, part_number=p.part_number,
                        name=p.name, quantity_used=u.quantity_used, unit_cost_snapshot=u.unit_cost_snapshot,
                        total_cost=(u.unit_cost_snapshot * u.quantity_used).quantize(Decimal("0.01")),
                        created_at=u.created_at) for u, p in rows]


def _intervention(db: Session, work_order_id: uuid.UUID, intervention_id: uuid.UUID):
    intervention = wo_repo.intervention(db, work_order_id, intervention_id)
    if intervention is None:
        raise NotFound("The intervention was not found on this work order.", code="intervention_not_found")
    return intervention


def list_parts_used(db: Session, work_order_id: uuid.UUID, intervention_id: uuid.UUID) -> list[PartUseRead]:
    wo.load(db, work_order_id)
    _intervention(db, work_order_id, intervention_id)
    return _part_use_reads(repo.parts_used(db, intervention_id))


def use_part(db: Session, ctx: TenantContext, work_order_id: uuid.UUID, intervention_id: uuid.UUID,
             data: PartUseCreate, ip: str | None) -> PartUseRead:
    work_order = wo.load_for_work(db, ctx, work_order_id)
    if work_order.status not in wo.WORKING:
        raise wo.NotInProgress()
    intervention = _intervention(db, work_order.id, intervention_id)
    part = _active(db, data.spare_part_id)
    _check_stock(part, -data.quantity)
    before = part.quantity_on_hand
    used = InterventionPart(intervention_id=intervention.id, spare_part_id=part.id, quantity_used=data.quantity)
    db.add(used)  # triggers: cost snapshot + consumption ledger row (-> stock)
    db.flush()
    db.refresh(used)
    _after_movement(db, ctx, part, before)
    audit.record(db, action="intervention.part_used", entity_type="intervention", entity_id=intervention.id,
                 changes={"spare_part_id": part.id, "quantity": data.quantity,
                          "unit_cost": used.unit_cost_snapshot, "balance_after": part.quantity_on_hand},
                 ip_address=ip)
    return _part_use_reads([(used, part)])[0]
