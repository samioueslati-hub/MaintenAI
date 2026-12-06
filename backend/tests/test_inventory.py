"""Inventory ledger: stock changes only through transactions, atomically and safely."""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime
from decimal import Decimal

import psycopg.errors as pg
import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError

from app.models import Intervention, InterventionPart, InventoryTransaction, SparePart
from tests.factories import make_equipment, make_spare_part, make_work_order, raises_pg, ts


def _receive(db, company_id, part_id, qty, tx_type="receipt"):
    db.execute(
        text("INSERT INTO inventory_transactions (company_id, spare_part_id, transaction_type, quantity_change) "
             "VALUES (:c, :p, :t, :q)"),
        {"c": company_id, "p": part_id, "t": tx_type, "q": qty},
    )


def _stock(member, part_id) -> int:
    with ts(member) as db:
        return db.scalar(select(SparePart.quantity_on_hand).where(SparePart.id == part_id))


def test_receipts_and_consumption_update_stock_through_the_ledger(tenant_a):
    with ts(tenant_a.manager) as db:
        part = make_spare_part(db, unit_cost=Decimal("12.50"))
        assert part.quantity_on_hand == 0
        db.add(InventoryTransaction(spare_part_id=part.id, transaction_type="opening_balance", quantity_change=5))
        db.add(InventoryTransaction(spare_part_id=part.id, transaction_type="receipt", quantity_change=7))
        db.flush()
        wo = make_work_order(db, make_equipment(db))
        part_id, wo_id = part.id, wo.id

    with ts(tenant_a.technician, require="intervention.record") as db:
        iv = Intervention(work_order_id=wo_id, performed_by_membership_id=tenant_a.technician.membership_id,
                          work_performed="Replaced bearing", started_at=datetime.now(UTC))
        db.add(iv)
        db.flush()
        used = InterventionPart(intervention_id=iv.id, spare_part_id=part_id, quantity_used=3)
        db.add(used)
        db.flush()
        assert used.unit_cost_snapshot == Decimal("12.50")
        used_id = used.id

    with ts(tenant_a.manager) as db:
        ledger = db.scalars(select(InventoryTransaction).where(
            InventoryTransaction.spare_part_id == part_id).order_by(InventoryTransaction.created_at,
                                                                    InventoryTransaction.id)).all()
        assert [(t.transaction_type, t.quantity_change, t.balance_after) for t in ledger] == [
            ("opening_balance", 5, 5), ("receipt", 7, 12), ("consumption", -3, 9)]
        consumption = ledger[-1]
        assert consumption.intervention_part_id == used_id
        assert consumption.work_order_id == wo_id
        assert consumption.created_by_membership_id == tenant_a.technician.membership_id
        assert sum(t.quantity_change for t in ledger) == 9
    assert _stock(tenant_a.manager, part_id) == 9


def test_overdraw_is_rejected_and_nothing_is_persisted(tenant_a):
    with ts(tenant_a.manager) as db:
        part = make_spare_part(db)
        _receive(db, tenant_a.company_id, part.id, 2)
        wo_id, part_id = make_work_order(db, make_equipment(db)).id, part.id
    with raises_pg(pg.CheckViolation, "stock_not_negative"):
        with ts(tenant_a.manager) as db:
            db.add(InventoryTransaction(spare_part_id=part_id, work_order_id=wo_id,
                                        transaction_type="consumption", quantity_change=-3))
            db.flush()
    assert _stock(tenant_a.manager, part_id) == 2
    with ts(tenant_a.manager) as db:
        assert len(db.scalars(select(InventoryTransaction.id).where(
            InventoryTransaction.spare_part_id == part_id)).all()) == 1


def test_negative_stock_only_when_explicitly_allowed(tenant_a):
    with ts(tenant_a.admin) as db:
        part = make_spare_part(db, allow_negative_stock=True)
        _receive(db, tenant_a.company_id, part.id, -4, "adjustment")
        part_id = part.id
    assert _stock(tenant_a.admin, part_id) == -4


def test_stock_cannot_be_written_directly(tenant_a):
    with ts(tenant_a.admin) as db:
        part_id = make_spare_part(db).id
    with raises_pg(pg.InsufficientPrivilege, "permission denied"):
        with ts(tenant_a.admin) as db:
            db.execute(update(SparePart).where(SparePart.id == part_id).values(quantity_on_hand=1000))
    with raises_pg(pg.InsufficientPrivilege, "permission denied"):
        with ts(tenant_a.admin) as db:
            db.execute(text("INSERT INTO spare_parts (company_id, part_number, name, quantity_on_hand) "
                            "VALUES (:c, 'X-1', 'x', 50)"), {"c": tenant_a.company_id})


@pytest.mark.parametrize("stmt", [
    "UPDATE inventory_transactions SET quantity_change = 100",
    "DELETE FROM inventory_transactions",
    "UPDATE intervention_parts SET quantity_used = 1",
    "DELETE FROM intervention_parts",
])
def test_ledger_and_consumption_history_are_append_only(tenant_a, stmt):
    with raises_pg(pg.InsufficientPrivilege, "permission denied"):
        with ts(tenant_a.admin) as db:
            db.execute(text(stmt))


def test_consumption_must_be_linked_and_signs_must_match(tenant_a):
    with ts(tenant_a.admin) as db:
        part = make_spare_part(db)
        _receive(db, tenant_a.company_id, part.id, 10)  # enough stock: isolate the ledger checks
        part_id = part.id
    with raises_pg(pg.CheckViolation, "consumption_is_linked"):
        with ts(tenant_a.admin) as db:
            _receive(db, tenant_a.company_id, part_id, -1, "consumption")
    with raises_pg(pg.CheckViolation, "quantity_sign_matches_type"):
        with ts(tenant_a.admin) as db:
            _receive(db, tenant_a.company_id, part_id, -5, "receipt")


def test_cannot_move_stock_of_another_tenant(tenant_a, tenant_b):
    with ts(tenant_b.admin) as db:
        part_b = make_spare_part(db).id
    with raises_pg(pg.ForeignKeyViolation):
        with ts(tenant_a.admin) as db:
            _receive(db, tenant_a.company_id, part_b, 10)
    assert _stock(tenant_b.admin, part_b) == 0


def test_concurrent_consumption_cannot_overdraw(tenant_a):
    """Two transactions each take 6 of 10. The row lock serialises them: one succeeds,
    the other fails the CHECK on the *updated* quantity. Final stock 4, never -2."""
    with ts(tenant_a.manager) as db:
        part = make_spare_part(db)
        _receive(db, tenant_a.company_id, part.id, 10)
        part_id, wo_id = part.id, make_work_order(db, make_equipment(db)).id

    first_inserted = threading.Event()
    release_first = threading.Event()
    outcome: dict[str, object] = {}

    def consume(name: str, hold: bool) -> None:
        try:
            with ts(tenant_a.manager) as db:
                db.add(InventoryTransaction(spare_part_id=part_id, work_order_id=wo_id,
                                            transaction_type="consumption", quantity_change=-6))
                db.flush()
                if hold:
                    first_inserted.set()
                    release_first.wait(10)
            outcome[name] = "ok"
        except DBAPIError as exc:
            outcome[name] = exc.orig

    t1 = threading.Thread(target=consume, args=("first", True))
    t1.start()
    assert first_inserted.wait(10)
    t2 = threading.Thread(target=consume, args=("second", False))
    t2.start()
    time.sleep(0.5)  # second is now blocked on the spare_parts row lock
    assert t2.is_alive()
    release_first.set()
    t1.join(10)
    t2.join(10)

    assert outcome["first"] == "ok"
    assert isinstance(outcome["second"], pg.CheckViolation)
    assert _stock(tenant_a.manager, part_id) == 4
