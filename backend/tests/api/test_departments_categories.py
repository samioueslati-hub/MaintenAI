"""Departments and equipment categories."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from tests.api.conftest import make_equipment

KINDS = [("departments", "department", "department.manage"),
         ("equipment-categories", "category", "equipment.manage")]


def _create(org, actor, path, name, **extra):
    return actor.client.post(org.url(f"/{path}"), headers=actor.headers, json={"name": name, **extra})


@pytest.mark.parametrize(("path", "entity", "_perm"), KINDS)
def test_lifecycle(org, superuser_engine, path, entity, _perm):
    created = _create(org, org.admin, path, "Atelier A", description="Usinage")
    assert created.status_code == 201, created.text
    group = created.json()
    url = org.url(f"/{path}/{group['id']}")

    renamed = org.admin.client.patch(url, headers=org.admin.headers, json={"name": "Atelier B"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Atelier B"
    assert renamed.json()["description"] == "Usinage"

    listed = org.viewer.client.get(org.url(f"/{path}"), headers=org.viewer.headers).json()
    assert [g["name"] for g in listed] == ["Atelier B"] and listed[0]["equipment_count"] == 0

    archived = org.admin.client.post(f"{url}/archive", headers=org.admin.headers)
    assert archived.status_code == 200 and archived.json()["archived_at"]
    assert org.admin.client.get(org.url(f"/{path}"), headers=org.admin.headers).json() == []
    with_archived = org.admin.client.get(org.url(f"/{path}"), headers=org.admin.headers,
                                         params={"include_archived": True}).json()
    assert len(with_archived) == 1
    edit_archived = org.admin.client.patch(url, headers=org.admin.headers, json={"name": "X"})
    assert edit_archived.status_code == 409 and edit_archived.json()["code"] == f"{entity}_archived"

    restored = org.admin.client.post(f"{url}/restore", headers=org.admin.headers)
    assert restored.status_code == 200 and restored.json()["archived_at"] is None
    again = org.admin.client.post(f"{url}/restore", headers=org.admin.headers)
    assert again.status_code == 409 and again.json()["code"] == f"{entity}_not_archived"

    with superuser_engine.connect() as conn:
        actions = conn.execute(text("SELECT action FROM audit_logs WHERE entity_id = :i ORDER BY created_at"),
                               {"i": group["id"]}).scalars().all()
    assert actions == [f"{entity}.created", f"{entity}.updated", f"{entity}.archived", f"{entity}.restored"]


@pytest.mark.parametrize(("path", "entity", "_perm"), KINDS)
def test_names_unique_among_active(org, path, entity, _perm):
    first = _create(org, org.admin, path, "Maintenance").json()
    duplicate = _create(org, org.admin, path, "MAINTENANCE")
    assert duplicate.status_code == 409 and duplicate.json()["code"] == f"{entity}_name_taken"
    org.admin.client.post(org.url(f"/{path}/{first['id']}/archive"), headers=org.admin.headers)
    second = _create(org, org.admin, path, "maintenance")  # archived names may be reused
    assert second.status_code == 201
    restore = org.admin.client.post(org.url(f"/{path}/{first['id']}/restore"), headers=org.admin.headers)
    assert restore.status_code == 409 and restore.json()["code"] == f"{entity}_name_taken"


def test_archive_refused_while_equipment_assigned(org):
    department = _create(org, org.admin, "departments", "Production").json()
    equipment = make_equipment(org, department_id=department["id"])
    listed = org.admin.client.get(org.url("/departments"), headers=org.admin.headers).json()
    assert listed[0]["equipment_count"] == 1
    response = org.admin.client.post(org.url(f"/departments/{department['id']}/archive"), headers=org.admin.headers)
    assert response.status_code == 409 and response.json()["code"] == "department_in_use"
    org.admin.client.post(org.url(f"/equipment/{equipment['id']}/archive"), headers=org.admin.headers)
    response = org.admin.client.post(org.url(f"/departments/{department['id']}/archive"), headers=org.admin.headers)
    assert response.status_code == 200


def test_permissions(org):
    # Managers hold equipment.manage but not department.manage.
    assert _create(org, org.manager, "equipment-categories", "Pompes").status_code == 201
    denied = _create(org, org.manager, "departments", "Logistique")
    assert denied.status_code == 403 and denied.json()["code"] == "permission_denied"
    for who in ("technician", "viewer"):
        actor = getattr(org, who)
        assert _create(org, actor, "equipment-categories", f"X-{who}").status_code == 403
        assert actor.client.get(org.url("/departments"), headers=actor.headers).status_code == 200


@pytest.mark.parametrize(("path", "entity", "_perm"), KINDS)
def test_cross_tenant(org, other_org, path, entity, _perm):
    theirs = _create(other_org, other_org.admin, path, "Secret").json()
    for method, suffix, body in (("get", "", None), ("patch", "", {"name": "Mine"}),
                                 ("post", "/archive", None), ("post", "/restore", None)):
        kwargs = {"json": body} if body else {}
        response = getattr(org.admin.client, method)(org.url(f"/{path}/{theirs['id']}{suffix}"),
                                                     headers=org.admin.headers, **kwargs)
        assert response.status_code == 404, (method, suffix)
        assert response.json()["code"] == f"{entity}_not_found"
    assert org.admin.client.get(org.url(f"/{path}"), headers=org.admin.headers).json() == []
    assert org.admin.client.get(org.url(f"/{path}/{uuid.uuid4()}"), headers=org.admin.headers).status_code == 404


@pytest.mark.parametrize("payload", [{"name": ""}, {"name": "   "}, {"name": "x" * 151},
                                     {"name": "x", "company_id": str(uuid.uuid4())}])
def test_validation(org, payload):
    assert org.admin.client.post(org.url("/departments"), headers=org.admin.headers, json=payload).status_code == 422


def test_archiving_waits_for_a_concurrent_assignment(org, sf):
    """Assigning equipment locks the group FOR SHARE until COMMIT, so a concurrent archive
    either sees the new equipment (409) or the assignment sees the archived group."""
    import threading

    from app.db.tenant import tenant_session
    from app.schemas.equipment import EquipmentCreate
    from app.services import equipment_service

    department = _create(org, org.admin, "departments", "Course").json()
    results = {}
    with tenant_session(org.admin.user_id, org.company_id, session_factory=sf) as db:
        equipment_service.create_equipment(
            db, EquipmentCreate(asset_code="RACE-1", name="Race", department_id=department["id"]), None)

        def archive():
            results["archive"] = org.admin.client.post(
                org.url(f"/departments/{department['id']}/archive"), headers=org.admin.headers)

        worker = threading.Thread(target=archive)
        worker.start()
        worker.join(timeout=1.5)
        assert worker.is_alive(), "archiving did not wait for the uncommitted assignment"
    worker.join(timeout=30)
    response = results["archive"]
    assert response.status_code == 409 and response.json()["code"] == "department_in_use"
