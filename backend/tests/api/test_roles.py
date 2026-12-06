"""Roles: listing, permission catalogue, custom role management and its guard rails."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from app.db.seed_data import PERMISSIONS
from tests.api.conftest import API


def _roles(org, actor):
    return actor.client.get(org.url("/roles"), headers=actor.headers)


def _create(org, actor, name, permissions, **extra):
    return actor.client.post(org.url("/roles"), headers=actor.headers,
                             json={"name": name, "permissions": permissions, **extra})


def _context(org, account):
    return account.client.get(org.url("/context"), headers=account.headers).json()


def test_permission_catalogue(account):
    response = account.client.get(f"{API}/permissions", headers=account.headers)
    assert response.status_code == 200
    assert {p["code"] for p in response.json()} == set(PERMISSIONS)


def test_list_roles(org):
    response = _roles(org, org.technician)
    assert response.status_code == 200
    by_key = {r["template_key"]: r for r in response.json()}
    assert set(by_key) == {"company_admin", "maintenance_manager", "technician", "viewer"}
    assert all(r["is_system"] and r["member_count"] == 1 for r in by_key.values())
    assert set(by_key["company_admin"]["permissions"]) == set(PERMISSIONS)
    assert by_key["viewer"]["permissions"] == sorted(by_key["viewer"]["permissions"])


def test_viewer_cannot_list_roles(org):
    assert _roles(org, org.viewer).status_code == 403


def test_create_update_delete_custom_role(org, superuser_engine):
    created = _create(org, org.admin, "Storekeeper", ["spare_part.view", "inventory.transact"],
                      description="Runs the store")
    assert created.status_code == 201, created.text
    role = created.json()
    assert role["is_system"] is False and role["template_key"] is None and role["member_count"] == 0
    assert role["permissions"] == ["inventory.transact", "spare_part.view"]

    url = org.url(f"/roles/{role['id']}")
    updated = org.admin.client.patch(url, headers=org.admin.headers, json={
        "name": "Store keeper", "permissions": ["spare_part.view", "spare_part.manage"]})
    assert updated.status_code == 200
    assert updated.json()["permissions"] == ["spare_part.manage", "spare_part.view"]
    assert updated.json()["description"] == "Runs the store"  # untouched

    assert org.admin.client.delete(url, headers=org.admin.headers).status_code == 204
    assert org.admin.client.get(url, headers=org.admin.headers).status_code == 404
    with superuser_engine.connect() as conn:
        actions = conn.execute(text("SELECT action FROM audit_logs WHERE company_id = :c AND entity_id = :r "
                                    "ORDER BY created_at"), {"c": org.company_id, "r": role["id"]}).scalars().all()
    assert actions == ["role.created", "role.updated", "role.deleted"]


def test_role_change_applies_to_holders_immediately(org):
    role = _create(org, org.admin, "Planner", ["maintenance_plan.view"]).json()
    member = org.join(role["id"], "planner")
    assert "maintenance_plan.manage" not in _context(org, member)["permissions"]
    org.admin.client.patch(org.url(f"/roles/{role['id']}"), headers=org.admin.headers,
                           json={"permissions": ["maintenance_plan.view", "maintenance_plan.manage"]})
    assert "maintenance_plan.manage" in _context(org, member)["permissions"]


def test_role_names_are_unique_case_insensitively(org):
    assert _create(org, org.admin, "Auditor", ["audit.view"]).status_code == 201
    duplicate = _create(org, org.admin, "AUDITOR", [])
    assert duplicate.status_code == 409 and duplicate.json()["code"] == "role_name_taken"
    system_name = _create(org, org.admin, "viewer", [])
    assert system_name.status_code == 409


def test_unknown_permissions_rejected(org):
    response = _create(org, org.admin, "Ghost", ["equipment.view", "equipment.teleport"])
    assert response.status_code == 422
    assert response.json()["code"] == "unknown_permission"
    assert "equipment.teleport" in response.json()["detail"]


@pytest.mark.parametrize("payload", [{"name": ""}, {"name": "x", "permissions": ["Not A Code"]},
                                     {"name": "x", "is_system": True}])
def test_role_validation(org, payload):
    response = org.admin.client.post(org.url("/roles"), headers=org.admin.headers, json=payload)
    assert response.status_code == 422


@pytest.mark.parametrize("who", ["manager", "technician", "viewer"])
def test_only_role_manage_can_change_roles(org, who):
    actor = getattr(org, who)
    assert _create(org, actor, "Nope", []).status_code == 403


def test_system_roles_are_read_only(org):
    url = org.url(f"/roles/{org.roles['viewer']}")
    patched = org.admin.client.patch(url, headers=org.admin.headers, json={"permissions": []})
    assert patched.status_code == 403 and patched.json()["code"] == "system_role_readonly"
    deleted = org.admin.client.delete(url, headers=org.admin.headers)
    assert deleted.status_code == 403
    assert "company.view" in _context(org, org.viewer)["permissions"]


def test_role_in_use_cannot_be_deleted(org):
    role = _create(org, org.admin, "Shift lead", ["work_order.view"]).json()
    member = org.join(role["id"], "lead")
    response = org.admin.client.delete(org.url(f"/roles/{role['id']}"), headers=org.admin.headers)
    assert response.status_code == 409 and response.json()["code"] == "role_in_use"
    org.admin.client.patch(org.url(f"/members/{member.membership_id}"), headers=org.admin.headers,
                           json={"role_id": org.roles["viewer"]})
    # The accepted invitation still references the role (history is kept).
    again = org.admin.client.delete(org.url(f"/roles/{role['id']}"), headers=org.admin.headers)
    assert again.status_code == 409


def test_delegated_role_manager_cannot_escalate(org):
    role_admin = _create(org, org.admin, "Role admin",
                         ["role.manage", "user.view", "work_order.view"]).json()
    delegate = org.join(role_admin["id"], "delegate")
    escalate = _create(org, delegate, "Backdoor", ["company.manage"])
    assert escalate.status_code == 403 and escalate.json()["code"] == "privilege_escalation"
    ok = _create(org, delegate, "Readers", ["work_order.view"])
    assert ok.status_code == 201
    # Cannot edit (even shrink) a role holding permissions the delegate lacks.
    broad = _create(org, org.admin, "Broad", ["company.manage"]).json()
    response = delegate.client.patch(org.url(f"/roles/{broad['id']}"), headers=delegate.headers,
                                     json={"permissions": []})
    assert response.status_code == 403
    # Nor add a permission to its own role.
    response = delegate.client.patch(org.url(f"/roles/{role_admin['id']}"), headers=delegate.headers,
                                     json={"permissions": ["role.manage", "user.view", "work_order.view",
                                                           "user.manage"]})
    assert response.status_code == 403


def test_cross_tenant_role_ids(org, other_org):
    foreign = org.url(f"/roles/{other_org.roles['viewer']}")
    assert org.admin.client.get(foreign, headers=org.admin.headers).status_code == 404
    custom = _create(other_org, other_org.admin, "Theirs", []).json()
    for method in ("get", "patch", "delete"):
        kwargs = {"json": {"name": "Mine"}} if method == "patch" else {}
        response = getattr(org.admin.client, method)(org.url(f"/roles/{custom['id']}"),
                                                     headers=org.admin.headers, **kwargs)
        assert response.status_code == 404, method
    assert org.admin.client.get(org.url(f"/roles/{uuid.uuid4()}"), headers=org.admin.headers).status_code == 404
