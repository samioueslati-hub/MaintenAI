"""Unique, check, foreign-key and exclusion constraints."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import psycopg.errors as pg
from sqlalchemy import delete, select, text, update

from app.models import (
    Company,
    Department,
    Equipment,
    EquipmentDowntimeEvent,
    Intervention,
    WorkOrder,
)
from tests.factories import (
    TEST_PASSWORD_HASH,
    make_equipment,
    make_spare_part,
    make_work_order,
    raises_pg,
    register_user,
    ts,
)


# ----------------------------------------------------------------------------- unique


def test_asset_code_unique_per_company_case_insensitive(tenant_a, tenant_b):
    with ts(tenant_a.admin) as db:
        make_equipment(db, asset_code="CNC-01")
    with ts(tenant_b.admin) as db:
        make_equipment(db, asset_code="CNC-01")  # other company: allowed
    with raises_pg(pg.UniqueViolation, "asset_code"):
        with ts(tenant_a.admin) as db:
            make_equipment(db, asset_code="cnc-01")


def test_part_number_unique_per_company(tenant_a, tenant_b):
    with ts(tenant_a.admin) as db:
        make_spare_part(db, part_number="BRG-6204")
    with ts(tenant_b.admin) as db:
        make_spare_part(db, part_number="BRG-6204")
    with raises_pg(pg.UniqueViolation, "part_number"):
        with ts(tenant_a.admin) as db:
            make_spare_part(db, part_number="brg-6204")


def test_user_email_unique_case_insensitive(unique):
    register_user(f"Someone-{unique}@test.maintenai.local")
    with raises_pg(pg.UniqueViolation, "email"):
        register_user(f"someone-{unique}@TEST.maintenai.local")


def test_company_slug_unique(tenant_a, tenant_b):
    from app.db.tenant import user_session

    with raises_pg(pg.UniqueViolation, "slug"):
        with user_session(tenant_b.admin.user_id) as db:
            db.execute(text("SELECT app.create_company_with_owner('Dup', :s)"), {"s": tenant_a.slug})


def test_qr_tokens_are_generated_unique_and_opaque(tenant_a):
    with ts(tenant_a.admin) as db:
        tokens = {make_equipment(db).qr_token for _ in range(5)}
        assert len(tokens) == 5
        assert all(len(t) == 32 and str(tenant_a.company_id) not in t for t in tokens)
        eq = make_equipment(db)
        old = eq.qr_token
        db.execute(update(Equipment).where(Equipment.id == eq.id).values(qr_token=text("app.new_opaque_token()")))
        db.refresh(eq)
        assert eq.qr_token != old


def test_archived_department_name_can_be_reused(tenant_a):
    with ts(tenant_a.admin) as db:
        db.add(Department(name="Packaging", archived_at=datetime.now(UTC)))
        db.add(Department(name="Packaging"))
        db.flush()
    with raises_pg(pg.UniqueViolation):
        with ts(tenant_a.admin) as db:
            db.add(Department(name="PACKAGING"))
            db.flush()


# ------------------------------------------------------------------------------ check


def test_plaintext_password_is_rejected():
    from app.db.tenant import anonymous_session

    with raises_pg(pg.CheckViolation, "password_hash_format"):
        with anonymous_session() as db:
            db.execute(text("SELECT app.register_user('p@test.maintenai.local', 'hunter2', 'P')"))
    assert TEST_PASSWORD_HASH.startswith("$argon2id$")


def test_enum_checks(tenant_a):
    with raises_pg(pg.CheckViolation, "criticality_valid"):
        with ts(tenant_a.admin) as db:
            make_equipment(db, criticality="extreme")
    with raises_pg(pg.CheckViolation, "status_valid"):
        with ts(tenant_a.admin) as db:
            make_equipment(db, status="broken")


def test_completed_work_order_requires_summary(tenant_a):
    with ts(tenant_a.admin) as db:
        wo = make_work_order(db, make_equipment(db)).id
    with raises_pg(pg.CheckViolation, "completed_requires_summary"):
        with ts(tenant_a.manager) as db:
            db.execute(update(WorkOrder).where(WorkOrder.id == wo).values(
                status="completed", completed_at=datetime.now(UTC)))
    with ts(tenant_a.manager) as db:
        db.execute(update(WorkOrder).where(WorkOrder.id == wo).values(
            status="completed", completed_at=datetime.now(UTC), completion_summary="Bearing replaced"))


def test_costs_cannot_be_negative(tenant_a):
    with raises_pg(pg.CheckViolation, "labor_cost_non_negative"):
        with ts(tenant_a.admin) as db:
            wo = make_work_order(db, make_equipment(db))
            db.add(Intervention(work_order_id=wo.id, performed_by_membership_id=tenant_a.admin.membership_id,
                                work_performed="x", labor_cost=-1, started_at=datetime.now(UTC)))
            db.flush()


def test_plan_reference_requires_preventive_type(tenant_a):
    with raises_pg(pg.CheckViolation, "plan_occurrence_pair"):
        with ts(tenant_a.admin) as db:
            make_work_order(db, make_equipment(db), plan_due_date=datetime.now(UTC).date())


def test_company_timezone_is_validated(tenant_a):
    with raises_pg(pg.InvalidParameterValue):
        with ts(tenant_a.admin) as db:
            db.execute(update(Company).where(Company.id == tenant_a.company_id).values(timezone="Mars/Olympus"))


# ------------------------------------------------------------------------ foreign keys


def test_equipment_with_history_cannot_be_deleted_but_can_be_archived(tenant_a):
    with ts(tenant_a.admin) as db:
        used = make_equipment(db)
        make_work_order(db, used)
        unused = make_equipment(db).id
        used_id = used.id
    with ts(tenant_a.admin) as db:
        db.execute(delete(Equipment).where(Equipment.id == unused))  # no history: allowed
    with raises_pg(pg.RestrictViolation):
        with ts(tenant_a.admin) as db:
            db.execute(delete(Equipment).where(Equipment.id == used_id))
    with ts(tenant_a.admin) as db:
        db.execute(update(Equipment).where(Equipment.id == used_id).values(archived_at=datetime.now(UTC)))
        assert db.scalars(select(WorkOrder.id).where(WorkOrder.equipment_id == used_id)).one()


def test_work_order_requires_existing_equipment(tenant_a):
    import uuid

    with raises_pg(pg.ForeignKeyViolation):
        with ts(tenant_a.admin) as db:
            db.add(WorkOrder(equipment_id=uuid.uuid4(), title="t", work_type="corrective"))
            db.flush()


# --------------------------------------------------------------------------- exclusion


def test_downtime_intervals_cannot_overlap(tenant_a):
    t0 = datetime(2026, 11, 1, 8, tzinfo=UTC)
    with ts(tenant_a.admin) as db:
        eq = make_equipment(db)
        other = make_equipment(db)
        db.add(EquipmentDowntimeEvent(equipment_id=eq.id, started_at=t0, ended_at=t0 + timedelta(hours=2)))
        # Adjacent interval and other equipment are fine.
        db.add(EquipmentDowntimeEvent(equipment_id=eq.id, started_at=t0 + timedelta(hours=2), ended_at=t0 + timedelta(hours=3)))
        db.add(EquipmentDowntimeEvent(equipment_id=other.id, started_at=t0, ended_at=None))
        db.flush()
        eq_id = eq.id
    with raises_pg(pg.ExclusionViolation):
        with ts(tenant_a.admin) as db:
            db.add(EquipmentDowntimeEvent(equipment_id=eq_id, started_at=t0 + timedelta(hours=1)))
            db.flush()
