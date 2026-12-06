"""Members: listing, role assignment, disabling, escalation and last-admin protection."""

from __future__ import annotations

import threading
import time
import uuid

import psycopg.errors as pg
import pytest
from sqlalchemy import select, text

from app.core.errors import AppError
from app.db.tenant import tenant_session
from app.models import CompanyMembership, Role
from tests.factories import raises_pg


def _members(org, account, **params):
    return account.client.get(org.url("/members"), headers=account.headers, params=params)


def _patch(org, actor, target, **body):
    return actor.client.patch(org.url(f"/members/{target.membership_id}"), headers=actor.headers, json=body)


def _context(org, account):
    return account.client.get(org.url("/context"), headers=account.headers)


def _custom_role(org, name, permissions):
    response = org.admin.client.post(org.url("/roles"), headers=org.admin.headers,
                                     json={"name": name, "permissions": permissions})
    assert response.status_code == 201, response.text
    return response.json()["id"]


# ------------------------------------------------------------------------ listing


def test_list_members_with_roles(org):
    response = _members(org, org.technician)  # technicians hold user.view
    assert response.status_code == 200
    page = response.json()
    assert page["total"] == 4 and len(page["items"]) == 4
    by_email = {m["email"]: m for m in page["items"]}
    assert by_email[org.viewer.email]["role"]["template_key"] == "viewer"
    assert "password_hash" not in response.text


def test_viewer_cannot_list_members(org):
    response = _members(org, org.viewer)
    assert response.status_code == 403 and response.json()["code"] == "permission_denied"


def test_pagination_filters_and_search(org):
    first = _members(org, org.admin, limit=2, offset=0).json()
    second = _members(org, org.admin, limit=2, offset=2).json()
    assert first["total"] == second["total"] == 4
    ids = {m["membership_id"] for m in first["items"] + second["items"]}
    assert len(ids) == 4
    only_viewers = _members(org, org.admin, role_id=org.roles["viewer"]).json()
    assert [m["email"] for m in only_viewers["items"]] == [org.viewer.email]
    found = _members(org, org.admin, search=org.viewer.email.split("@")[0].upper()).json()
    assert [m["email"] for m in found["items"]] == [org.viewer.email]
    assert _members(org, org.admin, search="%").json()["total"] == 4  # wildcards are inert
    assert _members(org, org.admin, limit=0).status_code == 422


def test_get_member_and_cross_tenant_ids(org, other_org):
    response = org.admin.client.get(org.url(f"/members/{org.viewer.membership_id}"), headers=org.admin.headers)
    assert response.status_code == 200 and response.json()["user_id"] == str(org.viewer.user_id)
    foreign = org.admin.client.get(org.url(f"/members/{other_org.viewer.membership_id}"),
                                   headers=org.admin.headers)
    assert foreign.status_code == 404 and foreign.json()["code"] == "member_not_found"
    patched = _patch(org, org.admin, other_org.viewer, status="disabled")
    assert patched.status_code == 404
    assert _context(other_org, other_org.viewer).status_code == 200  # untouched


def test_members_of_other_companies_are_invisible(org, other_org):
    emails = {m["email"] for m in _members(org, org.admin).json()["items"]}
    assert other_org.viewer.email not in emails


# ------------------------------------------------------------------------ role assignment


def test_admin_changes_a_role_with_immediate_effect(org, superuser_engine):
    assert "work_order.execute" not in _context(org, org.viewer).json()["permissions"]
    response = _patch(org, org.admin, org.viewer, role_id=org.roles["technician"])
    assert response.status_code == 200
    assert response.json()["role"]["template_key"] == "technician"
    # Same access token, next request: new permissions.
    assert "work_order.execute" in _context(org, org.viewer).json()["permissions"]
    with superuser_engine.connect() as conn:
        changes = conn.execute(text("SELECT changes FROM audit_logs WHERE company_id = :c "
                                    "AND action = 'member.updated'"), {"c": org.company_id}).scalar_one()
    assert changes["role_id"] == {"from": org.roles["viewer"], "to": org.roles["technician"]}


def test_disable_and_reenable(org):
    disabled = _patch(org, org.admin, org.technician, status="disabled")
    assert disabled.status_code == 200
    assert disabled.json()["status"] == "disabled" and disabled.json()["disabled_at"]
    denied = _context(org, org.technician)
    assert denied.status_code == 403 and denied.json()["code"] == "company_access_denied"
    picker = org.technician.client.get("/api/v1/me/companies", headers=org.technician.headers).json()
    assert picker[0]["status"] == "disabled"
    enabled = _patch(org, org.admin, org.technician, status="active")
    assert enabled.json()["status"] == "active" and enabled.json()["disabled_at"] is None
    assert _context(org, org.technician).status_code == 200


def test_cannot_modify_self(org):
    response = _patch(org, org.admin, org.admin, role_id=org.roles["viewer"])
    assert response.status_code == 403 and response.json()["code"] == "cannot_modify_self"


@pytest.mark.parametrize("who", ["manager", "technician", "viewer"])
def test_only_user_manage_can_change_members(org, who):
    actor = getattr(org, who)
    response = _patch(org, actor, org.viewer, status="disabled")
    assert response.status_code == 403 and response.json()["code"] == "permission_denied"


def test_unknown_or_foreign_role_is_rejected(org, other_org):
    for role_id in (str(uuid.uuid4()), other_org.roles["viewer"]):
        response = _patch(org, org.admin, org.viewer, role_id=role_id)
        assert response.status_code == 422 and response.json()["code"] == "unknown_role"


def test_empty_member_update_is_422(org):
    assert _patch(org, org.admin, org.viewer).status_code == 422


# ------------------------------------------------------------------------ escalation


@pytest.fixture
def people_manager(org):
    """A member allowed to manage people but holding few other permissions."""
    role_id = _custom_role(org, "People Manager", ["user.view", "user.manage", "company.view"])
    return org.join(role_id, "people")


def test_delegated_user_manage_cannot_promote_to_admin(org, people_manager):
    response = _patch(org, people_manager, org.viewer, role_id=org.roles["company_admin"])
    assert response.status_code == 403 and response.json()["code"] == "privilege_escalation"
    response = _patch(org, people_manager, org.viewer, role_id=org.roles["technician"])
    assert response.status_code == 403  # technician holds permissions people_manager lacks


def test_delegated_user_manage_cannot_touch_more_privileged_members(org, people_manager):
    for target in (org.admin, org.manager):
        response = _patch(org, people_manager, target, status="disabled")
        assert response.status_code == 403 and response.json()["code"] == "privilege_escalation"
    assert _context(org, org.admin).status_code == 200


def test_delegated_user_manage_within_own_permissions(org, people_manager):
    limited = _custom_role(org, "Directory", ["user.view"])
    target = org.join(limited, "directory")
    assert _patch(org, people_manager, target, status="disabled").status_code == 200


# ------------------------------------------------------------------------ last administrator


def test_last_admin_cannot_be_removed(org):
    superuser_role = _custom_role(org, "All but admin", sorted(_context(org, org.admin).json()["permissions"]))
    deputy = org.join(superuser_role, "deputy")
    for body in ({"status": "disabled"}, {"role_id": org.roles["viewer"]}):
        response = _patch(org, deputy, org.admin, **body)
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "last_admin"
    assert _context(org, org.admin).json()["role"]["template_key"] == "company_admin"


def test_second_admin_can_be_removed(org):
    assert _patch(org, org.admin, org.manager, role_id=org.roles["company_admin"]).status_code == 200
    assert _patch(org, org.manager, org.admin, role_id=org.roles["viewer"]).status_code == 200
    assert _context(org, org.manager).json()["role"]["template_key"] == "company_admin"


def test_database_enforces_last_admin_directly(org):
    """Even code bypassing the service cannot leave the company without an administrator."""
    with pytest.raises(Exception) as info:
        with tenant_session(org.admin.user_id, org.company_id) as db:
            m = db.get(CompanyMembership, uuid.UUID(org.admin.membership_id))
            m.role_id = uuid.UUID(org.roles["viewer"])
            db.flush()
    assert isinstance(getattr(info.value, "orig", None), pg.CheckViolation)
    assert info.value.orig.diag.constraint_name == "company_requires_admin"


def test_concurrent_mutual_demotion_leaves_one_admin(org):
    """Two administrators demote each other at the same time: the trigger's per-company
    lock serialises them and the second one fails."""
    assert _patch(org, org.admin, org.manager, role_id=org.roles["company_admin"]).status_code == 200
    viewer_role = uuid.UUID(org.roles["viewer"])
    second_error: list[BaseException] = []

    def demote_admin_as_manager() -> None:
        try:
            with tenant_session(org.manager.user_id, org.company_id) as db:
                m = db.get(CompanyMembership, uuid.UUID(org.admin.membership_id))
                m.role_id = viewer_role
                db.flush()  # blocks on the advisory lock held by the first transaction
        except BaseException as exc:  # noqa: BLE001
            second_error.append(exc)

    with tenant_session(org.admin.user_id, org.company_id) as first:
        m = first.get(CompanyMembership, uuid.UUID(org.manager.membership_id))
        m.role_id = viewer_role
        first.flush()  # trigger takes the lock; manager still counted? no: admin remains
        worker = threading.Thread(target=demote_admin_as_manager)
        worker.start()
        time.sleep(0.5)
        assert worker.is_alive()  # waiting for the lock
    worker.join(timeout=30)
    assert second_error and isinstance(getattr(second_error[0], "orig", None), pg.CheckViolation)
    assert _context(org, org.admin).json()["role"]["template_key"] == "company_admin"


def test_direct_sql_cannot_insert_memberships(org):
    with tenant_session(org.admin.user_id, org.company_id) as db, raises_pg(pg.InsufficientPrivilege):
        role = db.scalar(select(Role.id).where(Role.template_key == "viewer"))
        db.execute(text("INSERT INTO company_memberships (company_id, user_id, role_id) "
                        "VALUES (:c, :u, :r)"),
                   {"c": org.company_id, "u": uuid.uuid4(), "r": role})


def test_app_error_classes_have_distinct_codes():
    from app.services import invitation_service, member_service, role_service
    from app.services import authorization

    codes = [cls.code for module in (invitation_service, member_service, role_service, authorization)
             for cls in vars(module).values()
             if isinstance(cls, type) and issubclass(cls, AppError) and cls.__module__ == module.__name__]
    assert len(codes) == len(set(codes))
