"""Tenant isolation: the database must keep companies apart even when the application
asks for the wrong thing or a caller tampers with the tenant/user context."""

from __future__ import annotations

import uuid

import psycopg.errors as pg
import pytest
from sqlalchemy import func, select, text, update

from app.db.session import CrossTenantWriteError
from app.db.tenant import TenantAccessDenied, anonymous_session, tenant_session, user_session
from app.models import Company, CompanyMembership, Equipment, User, WorkOrder
from tests.factories import make_equipment, raises_pg, ts


def _equipment_ids(db) -> set[uuid.UUID]:
    return set(db.scalars(select(Equipment.id)))


def test_members_only_see_their_own_company(tenant_a, tenant_b):
    with ts(tenant_a.admin) as db:
        eq_a = make_equipment(db).id
    with ts(tenant_b.admin) as db:
        eq_b = make_equipment(db).id

    with ts(tenant_a.technician) as db:
        visible = _equipment_ids(db)
        assert eq_a in visible and eq_b not in visible
        assert db.get(Equipment, eq_b) is None
    with ts(tenant_b.viewer) as db:
        assert _equipment_ids(db) == {eq_b}


def test_requesting_a_foreign_company_is_denied(tenant_a, tenant_b):
    # A company id supplied by the client is only a request; membership is verified.
    with pytest.raises(TenantAccessDenied):
        with tenant_session(tenant_a.admin.user_id, tenant_b.company_id):
            pytest.fail("must not reach the body")


def test_unknown_company_and_malformed_ids_are_denied(tenant_a):
    with pytest.raises(TenantAccessDenied):
        with tenant_session(tenant_a.admin.user_id, uuid.uuid4()):
            pass
    with pytest.raises(TenantAccessDenied):
        with tenant_session(tenant_a.admin.user_id, "not-a-uuid"):
            pass


def test_forged_company_setting_yields_no_rows_and_blocks_writes(tenant_a, tenant_b):
    with ts(tenant_b.admin) as db:
        eq_b = make_equipment(db).id

    # Tamper inside a legitimate session: point the company setting at B.
    with ts(tenant_a.admin) as db:
        db.execute(
            text("SELECT set_config('app.current_company_id', :c, true)"),
            {"c": str(tenant_b.company_id)},
        )
        assert db.execute(text("SELECT app.current_company_id()")).scalar() is None
        assert db.scalar(select(func.count()).select_from(Equipment)) == 0
        assert db.execute(text("SELECT count(*) FROM equipment WHERE id = :i"), {"i": eq_b}).scalar() == 0

    with raises_pg(pg.InsufficientPrivilege, "row-level security"):
        with ts(tenant_a.admin) as db:
            db.execute(
                text("SELECT set_config('app.current_company_id', :c, true)"),
                {"c": str(tenant_b.company_id)},
            )
            db.execute(
                text("INSERT INTO equipment (company_id, asset_code, name) VALUES (:c, 'X1', 'x')"),
                {"c": tenant_b.company_id},
            )


def test_forged_user_setting_without_membership_yields_no_rows(tenant_a):
    with ts(tenant_a.admin) as db:
        make_equipment(db)
    with ts(tenant_a.admin) as db:
        db.execute(
            text("SELECT set_config('app.current_user_id', :u, true)"), {"u": str(uuid.uuid4())}
        )
        assert db.execute(text("SELECT app.current_company_id()")).scalar() is None
        assert db.scalar(select(func.count()).select_from(Equipment)) == 0


def test_malformed_context_value_fails_closed(tenant_a):
    with raises_pg(pg.InvalidTextRepresentation):
        with ts(tenant_a.admin) as db:
            db.execute(text("SELECT set_config('app.current_company_id', 'garbage', true)"))
            db.scalar(select(func.count()).select_from(Equipment))


def test_no_context_sees_nothing_and_cannot_write(tenant_a):
    with ts(tenant_a.admin) as db:
        make_equipment(db)
    with anonymous_session() as db:
        assert db.scalar(select(func.count()).select_from(Equipment)) == 0
        assert db.scalar(select(func.count()).select_from(Company)) == 0
        assert db.scalar(select(func.count()).select_from(User)) == 0
    with raises_pg(pg.InsufficientPrivilege, "row-level security"):
        with anonymous_session() as db:
            db.execute(
                text("INSERT INTO equipment (company_id, asset_code, name) VALUES (:c, 'X', 'x')"),
                {"c": tenant_a.company_id},
            )


def test_user_session_sees_own_memberships_but_no_tenant_data(tenant_a):
    with ts(tenant_a.admin) as db:
        make_equipment(db)
    with user_session(tenant_a.technician.user_id) as db:
        memberships = db.scalars(select(CompanyMembership)).all()
        assert [m.id for m in memberships] == [tenant_a.technician.membership_id]
        assert db.scalars(select(Company.id)).all() == [tenant_a.company_id]
        assert db.scalar(select(func.count()).select_from(Equipment)) == 0


def test_orm_refuses_rows_for_another_company(tenant_a, tenant_b):
    with pytest.raises(CrossTenantWriteError):
        with ts(tenant_a.admin) as db:
            db.add(Equipment(company_id=tenant_b.company_id, asset_code="X", name="x"))
            db.flush()


def test_raw_insert_for_another_company_violates_rls(tenant_a, tenant_b):
    with raises_pg(pg.InsufficientPrivilege, "row-level security"):
        with ts(tenant_a.admin) as db:
            db.execute(
                text("INSERT INTO equipment (company_id, asset_code, name) VALUES (:c, 'X', 'x')"),
                {"c": tenant_b.company_id},
            )


def test_company_id_can_never_be_updated(tenant_a, tenant_b):
    with ts(tenant_a.admin) as db:
        eq = make_equipment(db).id
    with raises_pg(pg.InsufficientPrivilege, "permission denied"):
        with ts(tenant_a.admin) as db:
            db.execute(update(Equipment).where(Equipment.id == eq).values(company_id=tenant_b.company_id))


def test_composite_fk_blocks_cross_tenant_references(tenant_a, tenant_b):
    with ts(tenant_b.admin) as db:
        eq_b = make_equipment(db).id
    # Even knowing B's equipment id, A cannot attach a work order to it.
    with raises_pg(pg.ForeignKeyViolation):
        with ts(tenant_a.admin) as db:
            db.add(WorkOrder(equipment_id=eq_b, title="t", work_type="corrective"))
            db.flush()


def test_users_and_companies_of_other_tenants_are_invisible(tenant_a, tenant_b):
    with ts(tenant_a.admin) as db:
        user_ids = set(db.scalars(select(User.id)))
        assert tenant_a.technician.user_id in user_ids
        assert tenant_b.admin.user_id not in user_ids
        assert set(db.scalars(select(Company.id))) == {tenant_a.company_id}
        assert db.scalars(
            select(CompanyMembership.id).where(CompanyMembership.company_id == tenant_b.company_id)
        ).all() == []


def test_user_can_only_update_own_profile(tenant_a):
    with ts(tenant_a.admin) as db:
        changed = db.execute(
            update(User).where(User.id == tenant_a.technician.user_id).values(full_name="Hacked")
        ).rowcount
        assert changed == 0
        assert db.execute(
            update(User).where(User.id == tenant_a.admin.user_id).values(full_name="Renamed")
        ).rowcount == 1


def test_disabled_membership_loses_access(tenant_a):
    with ts(tenant_a.admin, require="user.manage") as db:
        db.execute(
            update(CompanyMembership)
            .where(CompanyMembership.id == tenant_a.viewer.membership_id)
            .values(status="disabled", disabled_at=func.now())
        )
    with pytest.raises(TenantAccessDenied):
        with ts(tenant_a.viewer):
            pass


def test_suspended_company_and_inactive_user_lose_access(tenant_a, tenant_b, superuser_engine):
    # Staging via superuser: platform-admin features (suspend/deactivate) are a later phase.
    with superuser_engine.begin() as conn:
        conn.execute(text("UPDATE companies SET status = 'suspended' WHERE id = :c"), {"c": tenant_a.company_id})
        conn.execute(text("UPDATE users SET is_active = false WHERE id = :u"), {"u": tenant_b.viewer.user_id})
    with pytest.raises(TenantAccessDenied):
        with ts(tenant_a.admin):
            pass
    with pytest.raises(TenantAccessDenied):
        with ts(tenant_b.viewer):
            pass
    with ts(tenant_b.admin):
        pass  # unaffected


def test_application_role_cannot_disable_rls_or_bypass_it(tenant_a):
    with raises_pg(pg.InsufficientPrivilege, "must be owner"):
        with ts(tenant_a.admin) as db:
            db.execute(text("ALTER TABLE equipment DISABLE ROW LEVEL SECURITY"))
    with raises_pg(pg.InsufficientPrivilege, "row-level security"):
        with ts(tenant_a.admin) as db:
            db.execute(text("SET LOCAL row_security = off"))
            db.execute(text("SELECT count(*) FROM equipment")).scalar()
