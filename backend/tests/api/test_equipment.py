"""Equipment register and QR codes."""

from __future__ import annotations

import uuid
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from tests.api.conftest import make_equipment


def _group(org, path, name):
    response = org.admin.client.post(org.url(f"/{path}"), headers=org.admin.headers, json={"name": name})
    assert response.status_code == 201
    return response.json()


def _list(org, actor=None, **params):
    actor = actor or org.admin
    response = actor.client.get(org.url("/equipment"), headers=actor.headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


# ------------------------------------------------------------------------ CRUD


def test_register_equipment(org, superuser_engine):
    department = _group(org, "departments", "Production")
    category = _group(org, "equipment-categories", "Presses")
    created = make_equipment(org, asset_code="PRS-001", name="Presse 200T", department_id=department["id"],
                             category_id=category["id"], manufacturer="Schuler", serial_number="SN-42",
                             criticality="critical", installation_date="2020-03-15")
    assert created["department"] == {"id": department["id"], "name": "Production", "archived": False}
    assert created["category"]["name"] == "Presses"
    assert created["status"] == "operational" and created["criticality"] == "critical"
    assert len(created["qr_token"]) >= 32 and created["document_count"] == 0
    with superuser_engine.connect() as conn:
        row = conn.execute(text("SELECT company_id FROM equipment WHERE id = :i"), {"i": created["id"]}).one()
    assert str(row.company_id) == org.company_id  # stamped server-side


def test_asset_code_unique_case_insensitive(org, other_org):
    make_equipment(org, asset_code="CNC-01")
    duplicate = org.admin.client.post(org.url("/equipment"), headers=org.admin.headers,
                                      json={"asset_code": "cnc-01", "name": "Copy"})
    assert duplicate.status_code == 409 and duplicate.json()["code"] == "asset_code_taken"
    make_equipment(other_org, asset_code="CNC-01")  # other companies are independent


@pytest.mark.parametrize(
    "payload",
    [
        {"asset_code": "", "name": "x"},
        {"asset_code": "has space", "name": "x"},
        {"asset_code": "../etc", "name": "x"},
        {"asset_code": "A1", "name": ""},
        {"asset_code": "A1", "name": "x", "criticality": "extreme"},
        {"asset_code": "A1", "name": "x", "status": "broken"},
        {"asset_code": "A1", "name": "x", "installation_date": str(date.today() + timedelta(days=1))},
        {"asset_code": "A1", "name": "x", "qr_token": "a" * 40},
        {"asset_code": "A1", "name": "x", "company_id": str(uuid.uuid4())},
        {"asset_code": "A1", "name": "x", "archived_at": "2020-01-01T00:00:00Z"},
    ],
)
def test_validation(org, payload):
    response = org.admin.client.post(org.url("/equipment"), headers=org.admin.headers, json=payload)
    assert response.status_code == 422


def test_groups_must_be_active_and_local(org, other_org):
    archived = _group(org, "departments", "Old")
    org.admin.client.post(org.url(f"/departments/{archived['id']}/archive"), headers=org.admin.headers)
    foreign = _group(other_org, "equipment-categories", "Theirs")
    for body, code in (({"department_id": archived["id"]}, "invalid_department"),
                       ({"department_id": str(uuid.uuid4())}, "invalid_department"),
                       ({"category_id": foreign["id"]}, "invalid_category")):
        response = org.admin.client.post(org.url("/equipment"), headers=org.admin.headers,
                                         json={"asset_code": f"G-{uuid.uuid4().hex[:6]}", "name": "x", **body})
        assert response.status_code == 422 and response.json()["code"] == code


def test_update_and_audit(org, superuser_engine):
    equipment = make_equipment(org)
    url = org.url(f"/equipment/{equipment['id']}")
    response = org.manager.client.patch(url, headers=org.manager.headers,
                                        json={"status": "maintenance", "location": "Hall 2", "manufacturer": None})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "maintenance" and body["location"] == "Hall 2"
    with superuser_engine.connect() as conn:
        changes = conn.execute(text("SELECT changes FROM audit_logs WHERE entity_id = :i AND "
                                    "action = 'equipment.updated'"), {"i": equipment["id"]}).scalar_one()
    assert changes["status"] == {"from": "operational", "to": "maintenance"}
    assert "manufacturer" not in changes  # unchanged (already null)


def test_update_cannot_null_required_fields(org):
    equipment = make_equipment(org)
    for body in ({"name": None}, {"asset_code": None}, {"status": None}, {}):
        response = org.admin.client.patch(org.url(f"/equipment/{equipment['id']}"), headers=org.admin.headers,
                                          json=body)
        assert response.status_code == 422, body


def test_department_can_be_cleared_and_moved(org):
    a, b = _group(org, "departments", "A"), _group(org, "departments", "B")
    equipment = make_equipment(org, department_id=a["id"])
    url = org.url(f"/equipment/{equipment['id']}")
    moved = org.admin.client.patch(url, headers=org.admin.headers, json={"department_id": b["id"]}).json()
    assert moved["department"]["id"] == b["id"]
    cleared = org.admin.client.patch(url, headers=org.admin.headers, json={"department_id": None}).json()
    assert cleared["department"] is None


def test_archive_and_restore(org):
    equipment = make_equipment(org)
    url = org.url(f"/equipment/{equipment['id']}")
    archived = org.admin.client.post(f"{url}/archive", headers=org.admin.headers)
    assert archived.status_code == 200 and archived.json()["archived_at"]
    assert equipment["id"] not in {e["id"] for e in _list(org)["items"]}
    assert equipment["id"] in {e["id"] for e in _list(org, include_archived=True)["items"]}
    blocked = org.admin.client.patch(url, headers=org.admin.headers, json={"name": "x"})
    assert blocked.status_code == 409 and blocked.json()["code"] == "equipment_archived"
    assert org.admin.client.post(f"{url}/archive", headers=org.admin.headers).status_code == 409
    assert org.admin.client.get(url, headers=org.admin.headers).status_code == 200  # still readable
    assert org.admin.client.post(f"{url}/restore", headers=org.admin.headers).status_code == 200
    assert org.admin.client.post(f"{url}/restore", headers=org.admin.headers).json()["code"] == "equipment_not_archived"


def test_no_delete_endpoint(org):
    equipment = make_equipment(org)
    response = org.admin.client.delete(org.url(f"/equipment/{equipment['id']}"), headers=org.admin.headers)
    assert response.status_code == 405


# ------------------------------------------------------------------------ listing


def test_filters_search_and_pagination(org):
    pumps = _group(org, "equipment-categories", "Pompes")
    plant = _group(org, "departments", "Utilities")
    make_equipment(org, asset_code="PMP-1", name="Pompe A", category_id=pumps["id"], criticality="high")
    make_equipment(org, asset_code="PMP-2", name="Pompe B", category_id=pumps["id"], status="out_of_service")
    make_equipment(org, asset_code="CMP-1", name="Compresseur", department_id=plant["id"], serial_number="XZ-9")
    assert _list(org)["total"] == 3
    assert [e["asset_code"] for e in _list(org, category_id=pumps["id"])["items"]] == ["PMP-1", "PMP-2"]
    assert [e["asset_code"] for e in _list(org, status="out_of_service")["items"]] == ["PMP-2"]
    assert [e["asset_code"] for e in _list(org, criticality="high")["items"]] == ["PMP-1"]
    assert [e["asset_code"] for e in _list(org, department_id=plant["id"])["items"]] == ["CMP-1"]
    assert [e["asset_code"] for e in _list(org, search="xz-9")["items"]] == ["CMP-1"]
    assert _list(org, search="%")["total"] == 3  # wildcards are inert, not "match nothing"
    first, second = _list(org, limit=2), _list(org, limit=2, offset=2)
    assert first["total"] == 3 and len(first["items"]) == 2 and len(second["items"]) == 1
    response = org.admin.client.get(org.url("/equipment"), headers=org.admin.headers, params={"status": "bad"})
    assert response.status_code == 422


def test_every_member_can_read_equipment(org):
    equipment = make_equipment(org)
    for who in ("manager", "technician", "viewer"):
        actor = getattr(org, who)
        assert actor.client.get(org.url(f"/equipment/{equipment['id']}"), headers=actor.headers).status_code == 200


@pytest.mark.parametrize("who", ["technician", "viewer"])
def test_only_equipment_manage_can_write(org, who):
    actor = getattr(org, who)
    equipment = make_equipment(org)
    url = org.url(f"/equipment/{equipment['id']}")
    attempts = [
        actor.client.post(org.url("/equipment"), headers=actor.headers, json={"asset_code": "Z1", "name": "z"}),
        actor.client.patch(url, headers=actor.headers, json={"name": "z"}),
        actor.client.post(f"{url}/archive", headers=actor.headers),
        actor.client.post(f"{url}/qr/regenerate", headers=actor.headers),
    ]
    assert all(r.status_code == 403 and r.json()["code"] == "permission_denied" for r in attempts)


def test_cross_tenant_isolation(org, other_org):
    theirs = make_equipment(other_org, asset_code="SECRET-1")
    assert _list(org)["total"] == 0
    url = org.url(f"/equipment/{theirs['id']}")
    for method, suffix, kwargs in (("get", "", {}), ("patch", "", {"json": {"name": "x"}}),
                                   ("post", "/archive", {}), ("post", "/qr/regenerate", {}),
                                   ("get", "/qr", {}), ("get", "/documents", {})):
        response = getattr(org.admin.client, method)(f"{url}{suffix}", headers=org.admin.headers, **kwargs)
        assert response.status_code == 404, (method, suffix)
        assert response.json()["code"] == "equipment_not_found"
    # Using the other company's id in the path is a membership question: 403.
    response = org.admin.client.get(other_org.url(f"/equipment/{theirs['id']}"), headers=org.admin.headers)
    assert response.status_code == 403


# ------------------------------------------------------------------------ QR codes


def test_qr_lookup(org, other_org):
    equipment = make_equipment(org)
    found = org.technician.client.get(org.url(f"/equipment/by-qr/{equipment['qr_token']}"),
                                      headers=org.technician.headers)
    assert found.status_code == 200 and found.json()["id"] == equipment["id"]
    # Another company's member cannot resolve the token, even in their own company.
    foreign = other_org.admin.client.get(other_org.url(f"/equipment/by-qr/{equipment['qr_token']}"),
                                         headers=other_org.admin.headers)
    assert foreign.status_code == 404
    unknown = org.admin.client.get(org.url(f"/equipment/by-qr/{'a' * 32}"), headers=org.admin.headers)
    assert unknown.status_code == 404
    malformed = org.admin.client.get(org.url("/equipment/by-qr/bad%20token!!!!!!!!!!"), headers=org.admin.headers)
    assert malformed.status_code == 422


def test_qr_images(org, settings, monkeypatch):
    equipment = make_equipment(org)
    url = org.url(f"/equipment/{equipment['id']}/qr")
    svg = org.viewer.client.get(url, headers=org.viewer.headers)
    assert svg.status_code == 200 and svg.headers["content-type"].startswith("image/svg+xml")
    assert svg.content.lstrip().startswith(b"<?xml") or b"<svg" in svg.content[:200]
    png = org.viewer.client.get(url, headers=org.viewer.headers, params={"format": "png", "scale": 4})
    assert png.status_code == 200 and png.content.startswith(b"\x89PNG")
    assert org.viewer.client.get(url, headers=org.viewer.headers, params={"format": "gif"}).status_code == 422
    assert org.viewer.client.get(url, headers=org.viewer.headers, params={"scale": 99}).status_code == 422


def test_qr_payload_format(org, settings, monkeypatch):
    from app.services.equipment_service import qr_payload

    company = uuid.UUID(org.company_id)
    assert qr_payload(company, "tok") == f"MAINTENAI:EQ:{company}:tok"
    monkeypatch.setattr(settings, "frontend_url", "https://app.maintenai-test.com")
    assert qr_payload(company, "tok") == f"https://app.maintenai-test.com/scan/{company}/tok"


def test_qr_regeneration_invalidates_old_labels(org, superuser_engine):
    equipment = make_equipment(org)
    old = equipment["qr_token"]
    regenerated = org.admin.client.post(org.url(f"/equipment/{equipment['id']}/qr/regenerate"),
                                        headers=org.admin.headers)
    assert regenerated.status_code == 200
    new = regenerated.json()["qr_token"]
    assert new != old and len(new) >= 32
    assert org.admin.client.get(org.url(f"/equipment/by-qr/{old}"), headers=org.admin.headers).status_code == 404
    assert org.admin.client.get(org.url(f"/equipment/by-qr/{new}"), headers=org.admin.headers).status_code == 200
    with superuser_engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM audit_logs WHERE entity_id = :i AND "
                                 "action = 'equipment.qr_regenerated'"), {"i": equipment["id"]}).scalar_one() == 1


def test_managers_can_regenerate_qr_tokens(org):
    equipment = make_equipment(org)
    response = org.manager.client.post(org.url(f"/equipment/{equipment['id']}/qr/regenerate"),
                                       headers=org.manager.headers)
    assert response.status_code == 200 and response.json()["qr_token"] != equipment["qr_token"]


@pytest.mark.parametrize("params", [{"scale": 0}, {"scale": 41}, {"format": "gif"}, {"format": "svg+xml"}])
def test_qr_image_parameters_are_validated(org, params):
    equipment = make_equipment(org)
    response = org.viewer.client.get(org.url(f"/equipment/{equipment['id']}/qr"), headers=org.viewer.headers,
                                     params=params)
    assert response.status_code == 422
