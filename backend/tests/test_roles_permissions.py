"""Memberships, role assignment and permissions."""

from __future__ import annotations

from datetime import timedelta

import psycopg.errors as pg
import pytest
from sqlalchemy import delete, func, select, text, update

from app.db.seed import seed
from app.db.seed_data import PERMISSIONS, ROLE_TEMPLATES
from app.db.tenant import PermissionDenied, current_tenant, tenant_session
from app.models import CompanyMembership, Permission, Role, RolePermission
from tests.conftest import OWNER_URL
from tests.factories import (
    accept,
    build_tenant,
    invite,
    raises_pg,
    register_user,
    ts,
)


def test_new_company_gets_system_roles_and_creator_is_admin(tenant_a):
    with ts(tenant_a.admin) as db:
        roles = {r.template_key: r for r in db.scalars(select(Role))}
        assert set(roles) == set(ROLE_TEMPLATES)
        assert all(r.is_system for r in roles.values())
        for key, template in ROLE_TEMPLATES.items():
            codes = set(
                db.scalars(
                    select(Permission.code)
                    .join(RolePermission, RolePermission.permission_id == Permission.id)
                    .where(RolePermission.role_id == roles[key].id)
                )
            )
            assert codes == set(template["permissions"])
        ctx = current_tenant(db)
        assert ctx.role_id == roles["company_admin"].id
        assert ctx.permissions == frozenset(PERMISSIONS)


@pytest.mark.parametrize(
    ("member", "allowed"),
    [("admin", True), ("manager", True), ("technician", False), ("viewer", False)],
)
def test_permission_requirement_is_enforced(tenant_a, member, allowed):
    m = getattr(tenant_a, member)
    if allowed:
        with ts(m, require="work_order.assign"):
            pass
    else:
        with pytest.raises(PermissionDenied):
            with ts(m, require="work_order.assign"):
                pass


def test_has_permission_function_matches_context(tenant_a):
    with ts(tenant_a.technician) as db:
        assert db.execute(text("SELECT app.has_permission('intervention.record')")).scalar() is True
        assert db.execute(text("SELECT app.has_permission('audit.view')")).scalar() is False


def test_system_roles_cannot_be_edited_or_deleted(tenant_a):
    with ts(tenant_a.admin) as db:
        assert db.execute(update(Role).where(Role.is_system).values(name="Renamed")).rowcount == 0
        assert db.execute(delete(Role).where(Role.is_system)).rowcount == 0
        assert db.execute(delete(RolePermission)).rowcount == 0  # all belong to system roles


def test_custom_roles_require_role_manage(tenant_a):
    with ts(tenant_a.admin) as db:
        db.add(Role(name="Shift Lead"))
        db.flush()
        custom_id = db.scalars(select(Role.id).where(Role.name == "Shift Lead")).one()
        perm = db.scalars(select(Permission.id).where(Permission.code == "work_order.view")).one()
        db.add(RolePermission(role_id=custom_id, permission_id=perm))
    with raises_pg(pg.InsufficientPrivilege, "row-level security"):
        with ts(tenant_a.manager) as db:
            db.add(Role(name="Rogue"))
            db.flush()


def test_admin_can_reassign_roles_technician_cannot(tenant_a):
    with ts(tenant_a.admin) as db:
        viewer_role = db.scalars(select(Role.id).where(Role.template_key == "viewer")).one()
        admin_role = db.scalars(select(Role.id).where(Role.template_key == "company_admin")).one()

    # Technician attempts privilege escalation on their own membership.
    with ts(tenant_a.technician) as db:
        changed = db.execute(
            update(CompanyMembership)
            .where(CompanyMembership.id == tenant_a.technician.membership_id)
            .values(role_id=admin_role)
        ).rowcount
        assert changed == 0

    with ts(tenant_a.admin, require="user.manage") as db:
        db.execute(
            update(CompanyMembership)
            .where(CompanyMembership.id == tenant_a.technician.membership_id)
            .values(role_id=viewer_role)
        )
    with ts(tenant_a.technician) as db:
        assert current_tenant(db).role_name == "Viewer"


def test_membership_cannot_point_to_another_companys_role(tenant_a, tenant_b):
    with ts(tenant_b.admin) as db:
        foreign_role = db.scalars(select(Role.id).where(Role.template_key == "company_admin")).one()
    with raises_pg(pg.ForeignKeyViolation):
        with ts(tenant_a.admin) as db:
            db.execute(
                update(CompanyMembership)
                .where(CompanyMembership.id == tenant_a.viewer.membership_id)
                .values(role_id=foreign_role)
            )


def test_memberships_cannot_be_inserted_directly(tenant_a, tenant_b):
    """Joining a company only happens through create_company / invitation acceptance."""
    with ts(tenant_a.admin) as db:
        role = db.scalars(select(Role.id).where(Role.template_key == "viewer")).one()
    with raises_pg(pg.InsufficientPrivilege, "permission denied"):
        with ts(tenant_a.admin) as db:
            db.add(CompanyMembership(user_id=tenant_b.admin.user_id, role_id=role))
            db.flush()


def test_one_user_can_belong_to_several_companies_with_different_roles(tenant_a, tenant_b):
    token = invite(tenant_b.admin, tenant_a.technician.email, "maintenance_manager")
    accept(tenant_a.technician.user_id, token)
    with ts(tenant_a.technician) as db:
        assert current_tenant(db).role_name == "Technician"
    with tenant_session(tenant_a.technician.user_id, tenant_b.company_id) as db:
        assert current_tenant(db).role_name == "Maintenance Manager"


def test_invitation_rules(tenant_a, unique):
    email = f"invitee-{unique}@test.maintenai.local"
    other = register_user(f"other-{unique}@test.maintenai.local")
    invitee = register_user(email)

    token = invite(tenant_a.admin, email, "technician")
    with raises_pg(pg.InsufficientPrivilege, "invalid or expired"):
        accept(other, token)  # addressed to someone else
    accept(invitee, token)
    with raises_pg(pg.InsufficientPrivilege, "invalid or expired"):
        accept(invitee, token)  # already used

    expired = invite(tenant_a.admin, f"late-{unique}@test.maintenai.local", "viewer",
                     expires_in=timedelta(seconds=-1))
    late = register_user(f"late-{unique}@test.maintenai.local")
    with raises_pg(pg.InsufficientPrivilege, "invalid or expired"):
        accept(late, expired)


def test_company_creation_requires_authenticated_user():
    from app.db.tenant import anonymous_session

    with raises_pg(pg.InsufficientPrivilege, "authenticated user context required"):
        with anonymous_session() as db:
            db.execute(text("SELECT app.create_company_with_owner('X', 'x-co')"))


def test_seed_is_idempotent_and_syncs_existing_companies(tenant_a):
    from sqlalchemy import create_engine

    owner = create_engine(OWNER_URL)
    try:
        assert seed(owner)["role_changes"] == 0
    finally:
        owner.dispose()
    with ts(tenant_a.admin) as db:
        assert db.scalar(select(func.count()).select_from(Role).where(Role.is_system)) == len(ROLE_TEMPLATES)


def test_independent_tenants_are_built_entirely_through_application_paths():
    tenant = build_tenant("c")
    with ts(tenant.viewer) as db:
        assert current_tenant(db).permissions == frozenset(ROLE_TEMPLATES["viewer"]["permissions"])
