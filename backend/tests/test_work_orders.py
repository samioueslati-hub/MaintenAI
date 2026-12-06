"""Requests, work orders, status history, preventive generation and maintenance history."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from decimal import Decimal

import psycopg.errors as pg
import pytest
from sqlalchemy import func, select, text, update

from app.models import (
    Equipment,
    Intervention,
    InterventionPart,
    MaintenancePlanTask,
    MaintenanceRequest,
    WorkOrder,
    WorkOrderAssignment,
    WorkOrderStatusHistory,
    WorkOrderTask,
)
from tests.factories import (
    make_equipment,
    make_plan,
    make_spare_part,
    make_work_order,
    raises_pg,
    ts,
)

REF = re.compile(r"^(MR|WO)-\d{4}-\d{6}$")


def _request(db, equipment, member) -> MaintenanceRequest:
    req = MaintenanceRequest(
        equipment_id=equipment.id,
        requested_by_membership_id=member.membership_id,
        title="Abnormal noise",
        description="Spindle makes a grinding noise at high speed",
        priority="high",
    )
    db.add(req)
    db.flush()
    return req


def test_request_can_produce_several_work_orders(tenant_a):
    with ts(tenant_a.technician, require="maintenance_request.create") as db:
        eq = make_equipment(db)
        req = _request(db, eq, tenant_a.technician)
        assert REF.match(req.reference) and req.reference.startswith("MR-")
        req_id, eq_id = req.id, eq.id

    with ts(tenant_a.manager, require="maintenance_request.review") as db:
        db.execute(update(MaintenanceRequest).where(MaintenanceRequest.id == req_id).values(
            status="approved", reviewed_by_membership_id=tenant_a.manager.membership_id,
            reviewed_at=datetime.now(UTC)))
        eq = db.get(Equipment, eq_id)
        wo1 = make_work_order(db, eq, request_id=req_id, title="Diagnose")
        wo2 = make_work_order(db, eq, request_id=req_id, title="Replace spindle bearing")
        db.execute(update(MaintenanceRequest).where(MaintenanceRequest.id == req_id).values(status="converted"))
        assert wo1.reference != wo2.reference and REF.match(wo1.reference)

    with ts(tenant_a.viewer) as db:
        req = db.get(MaintenanceRequest, req_id)
        assert {w.title for w in req.work_orders} == {"Diagnose", "Replace spindle bearing"}
        assert [(h.from_status, h.to_status) for h in req.status_history] == [
            (None, "submitted"), ("submitted", "approved"), ("approved", "converted"),
        ]
        assert req.status_history[0].changed_by_membership_id == tenant_a.technician.membership_id
        assert req.status_history[1].changed_by_membership_id == tenant_a.manager.membership_id


def test_references_are_sequential_per_company(tenant_a, tenant_b):
    def refs(tenant):
        with ts(tenant.admin) as db:
            eq = make_equipment(db)
            return [make_work_order(db, eq).reference for _ in range(3)]

    a, b = refs(tenant_a), refs(tenant_b)
    year = datetime.now(UTC).year
    assert a == [f"WO-{year}-{n:06d}" for n in (1, 2, 3)]
    assert b == a  # independent counters


def test_client_supplied_reference_is_ignored(tenant_a):
    with ts(tenant_a.admin) as db:
        wo = make_work_order(db, make_equipment(db), reference="WO-HACKED")
        db.refresh(wo)  # the trigger overwrote the client value server-side
        assert wo.reference != "WO-HACKED" and REF.match(wo.reference)


def test_work_order_status_history_is_recorded_and_append_only(tenant_a):
    with ts(tenant_a.manager) as db:
        wo = make_work_order(db, make_equipment(db))
        db.add(WorkOrderAssignment(work_order_id=wo.id, membership_id=tenant_a.technician.membership_id))
        db.execute(update(WorkOrder).where(WorkOrder.id == wo.id).values(status="assigned"))
        wo_id = wo.id
    with ts(tenant_a.technician) as db:
        db.execute(text("SELECT set_config('app.status_change_note', 'Started on night shift', true)"))
        db.execute(update(WorkOrder).where(WorkOrder.id == wo_id).values(
            status="in_progress", started_at=datetime.now(UTC)))
        db.execute(update(WorkOrder).where(WorkOrder.id == wo_id).values(priority="critical"))  # no status change

    with ts(tenant_a.viewer) as db:
        rows = db.scalars(select(WorkOrderStatusHistory).where(
            WorkOrderStatusHistory.work_order_id == wo_id).order_by(WorkOrderStatusHistory.changed_at)).all()
        assert [(r.from_status, r.to_status) for r in rows] == [
            (None, "pending"), ("pending", "assigned"), ("assigned", "in_progress")]
        assert rows[2].changed_by_membership_id == tenant_a.technician.membership_id
        assert rows[2].note == "Started on night shift"

    for stmt in (
        "UPDATE work_order_status_history SET to_status = 'completed'",
        "DELETE FROM work_order_status_history",
        "INSERT INTO work_order_status_history (company_id, work_order_id, to_status) "
        f"VALUES ('{tenant_a.company_id}', '{wo_id}', 'completed')",
    ):
        with raises_pg(pg.InsufficientPrivilege, "permission denied"):
            with ts(tenant_a.admin) as db:
                db.execute(text(stmt))


def test_technician_updates_only_assigned_work_orders(tenant_a):
    with ts(tenant_a.manager) as db:
        eq = make_equipment(db)
        mine = make_work_order(db, eq)
        other = make_work_order(db, eq)
        db.add(WorkOrderAssignment(work_order_id=mine.id, membership_id=tenant_a.technician.membership_id))
        mine_id, other_id = mine.id, other.id
    with ts(tenant_a.technician) as db:
        assert db.execute(update(WorkOrder).where(WorkOrder.id == other_id).values(status="in_progress")).rowcount == 0
        assert db.execute(update(WorkOrder).where(WorkOrder.id == mine_id).values(status="in_progress")).rowcount == 1
    with ts(tenant_a.viewer) as db:
        assert db.execute(update(WorkOrder).where(WorkOrder.id == mine_id).values(status="on_hold")).rowcount == 0


def test_preventive_generation_snapshots_tasks_and_is_idempotent(tenant_a):
    due = date(2027, 1, 15)
    with ts(tenant_a.manager, require="maintenance_plan.manage") as db:
        eq = make_equipment(db)
        plan = make_plan(db, eq, ["Check oil level", "Grease bearings", "Inspect belts"],
                         assigned_membership_id=tenant_a.technician.membership_id)
        plan_id = plan.id
        wo_id = db.execute(text("SELECT app.create_work_order_from_plan(:p, :d)"), {"p": plan_id, "d": due}).scalar_one()
        again = db.execute(text("SELECT app.create_work_order_from_plan(:p, :d)"), {"p": plan_id, "d": due}).scalar_one()
        assert again == wo_id
        next_wo = db.execute(text("SELECT app.create_work_order_from_plan(:p, :d)"),
                             {"p": plan_id, "d": date(2027, 2, 15)}).scalar_one()
        assert next_wo != wo_id

        # Editing the plan afterwards must not alter the generated work order.
        db.execute(update(MaintenancePlanTask).where(MaintenancePlanTask.plan_id == plan_id,
                   MaintenancePlanTask.sequence_number == 1).values(description="CHANGED"))
        db.execute(text("DELETE FROM maintenance_plan_tasks WHERE plan_id = :p AND sequence_number = 3"), {"p": plan_id})

    with ts(tenant_a.technician) as db:
        wo = db.get(WorkOrder, wo_id)
        assert wo.work_type == "preventive" and wo.plan_due_date == due and wo.status == "assigned"
        assert [t.description for t in wo.tasks] == ["Check oil level", "Grease bearings", "Inspect belts"]
        assert all(t.source_plan_task_id for t in wo.tasks)
        assert [a.membership_id for a in wo.assignments] == [tenant_a.technician.membership_id]
        assert db.scalar(select(func.count()).select_from(WorkOrder).where(WorkOrder.plan_id == plan_id)) == 2


def test_duplicate_plan_occurrence_is_rejected_at_database_level(tenant_a):
    with raises_pg(pg.UniqueViolation, "plan_occurrence"):
        with ts(tenant_a.manager) as db:
            eq = make_equipment(db)
            plan = make_plan(db, eq, ["x"])
            for _ in range(2):
                make_work_order(db, eq, plan_id=plan.id, plan_due_date=date(2027, 3, 1), work_type="preventive")


def test_cannot_generate_from_another_tenants_plan(tenant_a, tenant_b):
    with ts(tenant_b.manager) as db:
        plan_b = make_plan(db, make_equipment(db), ["x"]).id
    with raises_pg(pg.NoDataFound, "not found"):
        with ts(tenant_a.manager) as db:
            db.execute(text("SELECT app.create_work_order_from_plan(:p, :d)"), {"p": plan_b, "d": date(2027, 1, 1)})


def test_intervention_requires_a_work_order(tenant_a):
    with raises_pg(pg.NotNullViolation):
        with ts(tenant_a.technician) as db:
            db.add(Intervention(performed_by_membership_id=tenant_a.technician.membership_id,
                                work_performed="x", started_at=datetime.now(UTC)))
            db.flush()


def test_task_checklist_completion_consistency(tenant_a):
    with ts(tenant_a.manager) as db:
        wo = make_work_order(db, make_equipment(db))
        wo.tasks.append(WorkOrderTask(description="Check", sequence_number=1))
        db.flush()
        task_id = wo.tasks[0].id
    with raises_pg(pg.CheckViolation, "completion_consistent"):
        with ts(tenant_a.manager) as db:
            db.execute(update(WorkOrderTask).where(WorkOrderTask.id == task_id).values(is_completed=True))


def test_maintenance_history_of_equipment(tenant_a):
    """History = work orders + interventions + parts for one equipment, incl. archived."""
    with ts(tenant_a.manager) as db:
        eq = make_equipment(db)
        other_eq = make_equipment(db)
        part = make_spare_part(db, unit_cost=Decimal("20.00"))
        db.execute(text(
            "INSERT INTO inventory_transactions (company_id, spare_part_id, transaction_type, quantity_change) "
            "VALUES (:c, :p, 'receipt', 10)"), {"c": tenant_a.company_id, "p": part.id})
        wo = make_work_order(db, eq)
        make_work_order(db, other_eq)
        iv = Intervention(work_order_id=wo.id, performed_by_membership_id=tenant_a.technician.membership_id,
                          work_performed="Replaced bearing", root_cause="Wear", labor_minutes=90,
                          labor_cost=Decimal("45.00"), other_cost=Decimal("5.00"),
                          started_at=datetime(2026, 11, 2, 8, tzinfo=UTC),
                          completed_at=datetime(2026, 11, 2, 9, 30, tzinfo=UTC))
        db.add(iv)
        db.flush()
        db.add(InterventionPart(intervention_id=iv.id, spare_part_id=part.id, quantity_used=2))
        db.execute(update(WorkOrder).where(WorkOrder.id == wo.id).values(
            status="completed", completed_at=datetime(2026, 11, 2, 9, 30, tzinfo=UTC),
            completion_summary="Bearing replaced, machine back in service"))
        db.execute(update(Equipment).where(Equipment.id == eq.id).values(archived_at=datetime.now(UTC)))
        eq_id = eq.id

    with ts(tenant_a.viewer) as db:
        history = db.execute(text(
            """
            SELECT wo.reference, wo.status, i.work_performed,
                   i.labor_cost + i.other_cost
                     + COALESCE((SELECT sum(ip.quantity_used * ip.unit_cost_snapshot)
                                 FROM intervention_parts ip WHERE ip.intervention_id = i.id), 0) AS cost
            FROM work_orders wo
            LEFT JOIN interventions i ON i.work_order_id = wo.id
            WHERE wo.equipment_id = :e
            ORDER BY wo.created_at
            """), {"e": eq_id}).all()
        assert len(history) == 1
        assert history[0].status == "completed"
        assert history[0].work_performed == "Replaced bearing"
        assert history[0].cost == Decimal("90.00")  # 45 + 5 + 2 x 20


@pytest.mark.parametrize("bad_status", ["done", "COMPLETED"])
def test_invalid_work_order_status(tenant_a, bad_status):
    with raises_pg(pg.CheckViolation, "status_valid"):
        with ts(tenant_a.admin) as db:
            make_work_order(db, make_equipment(db), status=bad_status)
