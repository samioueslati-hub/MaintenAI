"""Maintenance requests: submission, review workflow, conversion, attachments, isolation."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.api.conftest import make_equipment

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 128
PDF = b"%PDF-1.7\n" + b"0" * 2048


def submit(org, actor=None, equipment=None, **fields):
    actor = actor or org.technician
    equipment = equipment or make_equipment(org)
    body = {"equipment_id": equipment["id"], "title": "Fuite d'huile", "description": "Fuite sous la presse",
            "priority": "high", **fields}
    response = actor.client.post(org.url("/maintenance-requests"), headers=actor.headers, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def act(org, actor, request_id, action, json=None):
    return actor.client.post(org.url(f"/maintenance-requests/{request_id}/{action}"), headers=actor.headers,
                             json=json)


def notifications(engine, membership_id, kind):
    with engine.connect() as conn:
        return conn.execute(text("SELECT title FROM notifications WHERE membership_id = :m AND type = :t"),
                            {"m": membership_id, "t": kind}).scalars().all()


def test_submit_and_notify_reviewers(org, superuser_engine):
    request = submit(org)
    assert request["reference"].startswith("MR-") and request["status"] == "submitted"
    assert request["requested_by"]["membership_id"] == org.technician.membership_id
    assert request["requested_by"]["full_name"]
    assert [h["to_status"] for h in request["status_history"]] == ["submitted"]
    assert request["status_history"][0]["changed_by"]["membership_id"] == org.technician.membership_id
    # Reviewers (admin, manager) are notified; the requester and the viewer are not.
    assert notifications(superuser_engine, org.manager.membership_id, "maintenance_request_created")
    assert notifications(superuser_engine, org.admin.membership_id, "maintenance_request_created")
    assert not notifications(superuser_engine, org.technician.membership_id, "maintenance_request_created")


def test_review_approve_convert(org, superuser_engine):
    request = submit(org)
    rid = request["id"]
    assert act(org, org.manager, rid, "review", {"note": "Je regarde"}).json()["status"] == "under_review"
    approved = act(org, org.manager, rid, "approve").json()
    assert approved["status"] == "approved"
    assert approved["reviewed_by"]["membership_id"] == org.manager.membership_id and approved["reviewed_at"]

    converted = act(org, org.manager, rid, "convert", {
        "assignee_membership_ids": [org.technician.membership_id], "tasks": ["Isoler", "Remplacer le joint"],
        "note": "Urgent"})
    assert converted.status_code == 201, converted.text
    work_order = converted.json()
    assert work_order["request_id"] == rid and work_order["work_type"] == "corrective"
    assert work_order["title"] == "Fuite d'huile" and work_order["priority"] == "high"
    assert work_order["status"] == "assigned" and [t["description"] for t in work_order["tasks"]] == [
        "Isoler", "Remplacer le joint"]

    detail = org.viewer.client.get(org.url(f"/maintenance-requests/{rid}"), headers=org.viewer.headers).json()
    assert detail["status"] == "converted" and detail["work_order_ids"] == [work_order["id"]]
    history = detail["status_history"]
    assert [h["to_status"] for h in history] == ["submitted", "under_review", "approved", "converted"]
    assert history[1]["note"] == "Je regarde"
    assert history[3]["note"] == f"Work order {work_order['reference']}: Urgent"
    assert detail["reviewed_by"]["membership_id"] == org.manager.membership_id  # the approver
    with superuser_engine.connect() as conn:
        actions = conn.execute(text("SELECT action FROM audit_logs WHERE entity_id = :i ORDER BY created_at"),
                               {"i": rid}).scalars().all()
    assert actions == ["maintenance_request.created", "maintenance_request.under_review",
                       "maintenance_request.approved", "maintenance_request.converted"]


def test_direct_conversion_sets_the_reviewer(org):
    request = submit(org)
    work_order = act(org, org.admin, request["id"], "convert", {"title": "Changer le joint"}).json()
    assert work_order["title"] == "Changer le joint" and work_order["status"] == "pending"
    detail = org.admin.client.get(org.url(f"/maintenance-requests/{request['id']}"), headers=org.admin.headers).json()
    assert detail["status"] == "converted" and detail["reviewed_by"]["membership_id"] == org.admin.membership_id


def test_reject_is_final(org):
    request = submit(org)
    rid = request["id"]
    assert act(org, org.manager, rid, "reject", {}).status_code == 422  # reason required
    rejected = act(org, org.manager, rid, "reject", {"reason": "Pas une panne"}).json()
    assert rejected["status"] == "rejected" and rejected["rejection_reason"] == "Pas une panne"
    assert rejected["status_history"][-1]["note"] == "Pas une panne"
    for action, body in (("approve", None), ("convert", {}), ("review", None)):
        response = act(org, org.manager, rid, action, body)
        assert response.status_code == 409 and response.json()["code"] == "maintenance_request_closed"
    response = org.technician.client.patch(org.url(f"/maintenance-requests/{rid}"), headers=org.technician.headers,
                                           json={"title": "x"})
    assert response.status_code == 409


def test_invalid_transition(org):
    request = submit(org)
    act(org, org.manager, request["id"], "approve")
    response = act(org, org.manager, request["id"], "review")
    assert response.status_code == 409 and response.json()["code"] == "invalid_status_transition"


def test_who_can_edit(org):
    request = submit(org)
    url = org.url(f"/maintenance-requests/{request['id']}")
    other_tech = org.join(org.roles["technician"], "tech2")
    response = other_tech.client.patch(url, headers=other_tech.headers, json={"title": "Hack"})
    assert response.status_code == 403 and response.json()["code"] == "maintenance_request_not_editable"
    assert org.technician.client.patch(url, headers=org.technician.headers,
                                       json={"description": "Plus de détails"}).status_code == 200
    act(org, org.manager, request["id"], "review")
    response = org.technician.client.patch(url, headers=org.technician.headers, json={"title": "x"})
    assert response.status_code == 409 and response.json()["code"] == "maintenance_request_under_review"
    response = org.manager.client.patch(url, headers=org.manager.headers, json={"priority": "critical"})
    assert response.status_code == 200 and response.json()["priority"] == "critical"
    other_equipment = make_equipment(org)
    response = org.manager.client.patch(url, headers=org.manager.headers, json={"equipment_id": other_equipment["id"]})
    assert response.status_code == 409  # equipment only while submitted


def test_permissions(org):
    equipment = make_equipment(org)
    response = org.viewer.client.post(org.url("/maintenance-requests"), headers=org.viewer.headers,
                                      json={"equipment_id": equipment["id"], "title": "x", "description": "y"})
    assert response.status_code == 403
    request = submit(org, equipment=equipment)
    for action, body in (("review", None), ("approve", None), ("reject", {"reason": "x"}), ("convert", {})):
        response = act(org, org.technician, request["id"], action, body)
        assert response.status_code == 403 and response.json()["code"] == "permission_denied", action
    # The viewer can read.
    assert org.viewer.client.get(org.url("/maintenance-requests"), headers=org.viewer.headers).json()["total"] == 1


def test_equipment_must_be_active_and_local(org, other_org):
    archived = make_equipment(org)
    org.admin.client.post(org.url(f"/equipment/{archived['id']}/archive"), headers=org.admin.headers)
    theirs = make_equipment(other_org)
    for equipment in (archived, theirs):
        response = org.technician.client.post(org.url("/maintenance-requests"), headers=org.technician.headers,
                                              json={"equipment_id": equipment["id"], "title": "x", "description": "y"})
        assert response.status_code == 422 and response.json()["code"] == "invalid_equipment"


def test_tenant_isolation(org, other_org):
    theirs = submit(other_org)
    url = org.url(f"/maintenance-requests/{theirs['id']}")
    assert org.admin.client.get(url, headers=org.admin.headers).status_code == 404
    assert act(org, org.admin, theirs["id"], "approve").status_code == 404
    assert org.admin.client.get(org.url("/maintenance-requests"), headers=org.admin.headers).json()["total"] == 0


def test_more_work_orders_from_a_request(org):
    request = submit(org)
    work_orders = org.url("/work-orders")
    body = {"request_id": request["id"], "title": "Suite"}
    response = org.manager.client.post(work_orders, headers=org.manager.headers, json=body)
    assert response.status_code == 409 and response.json()["code"] == "request_not_approved"
    act(org, org.manager, request["id"], "approve")
    response = org.manager.client.post(work_orders, headers=org.manager.headers,
                                       json={**body, "equipment_id": make_equipment(org)["id"]})
    assert response.status_code == 422 and response.json()["code"] == "equipment_mismatch"
    first = org.manager.client.post(work_orders, headers=org.manager.headers, json=body).json()
    assert first["equipment"]["id"] == request["equipment"]["id"]
    detail = org.manager.client.get(org.url(f"/maintenance-requests/{request['id']}"), headers=org.manager.headers)
    assert detail.json()["status"] == "converted"
    second = org.manager.client.post(work_orders, headers=org.manager.headers, json=body)
    assert second.status_code == 201
    detail = org.manager.client.get(org.url(f"/maintenance-requests/{request['id']}"), headers=org.manager.headers)
    assert detail.json()["work_order_ids"] == [first["id"], second.json()["id"]]


def test_filters(org):
    mine = submit(org, title="Bruit moteur")
    other_tech = org.join(org.roles["technician"], "tech2")
    submit(org, actor=other_tech, title="Capteur HS", priority="low")
    url = org.url("/maintenance-requests")

    def ids(**params):
        return [r["id"] for r in org.technician.client.get(url, headers=org.technician.headers,
                                                           params=params).json()["items"]]

    assert ids(mine=True) == [mine["id"]]
    assert ids(search="moteur") == [mine["id"]]
    assert ids(search=mine["reference"].lower()) == [mine["id"]]
    assert len(ids(priority="low")) == 1 and len(ids()) == 2
    assert ids(status="approved") == []


# ------------------------------------------------------------------------ attachments


def _attach(org, actor, request_id, name="photo.png", content=PNG):
    return actor.client.post(org.url(f"/maintenance-requests/{request_id}/attachments"), headers=actor.headers,
                             files={"file": (name, content, "application/octet-stream")})


def test_attachments(org, isolated_storage):
    request = submit(org)
    photo = _attach(org, org.technician, request["id"])
    assert photo.status_code == 201, photo.text
    assert photo.json()["attachment_type"] == "photo" and photo.json()["content_type"] == "image/png"
    big = _attach(org, org.technician, request["id"], name="rapport.pdf", content=b"%PDF-" + b"0" * 1_500_000)
    assert big.status_code == 201  # above the JSON body limit: the upload limit applies to this route
    assert big.json()["attachment_type"] == "document"
    assert _attach(org, org.technician, request["id"], name="x.html", content=b"<script>").status_code == 415

    base = org.url(f"/maintenance-requests/{request['id']}/attachments")
    listed = org.viewer.client.get(base, headers=org.viewer.headers).json()
    assert [a["file_name"] for a in listed] == ["photo.png", "rapport.pdf"]
    content = org.viewer.client.get(f"{base}/{photo.json()['id']}/content", headers=org.viewer.headers)
    assert content.status_code == 200 and content.content == PNG
    assert content.headers["content-disposition"].startswith("attachment;")
    detail = org.viewer.client.get(org.url(f"/maintenance-requests/{request['id']}"), headers=org.viewer.headers)
    assert detail.json()["attachment_count"] == 2

    other_tech = org.join(org.roles["technician"], "tech2")
    assert _attach(org, other_tech, request["id"]).status_code == 403
    assert other_tech.client.delete(f"{base}/{photo.json()['id']}", headers=other_tech.headers).status_code == 403
    assert org.technician.client.delete(f"{base}/{photo.json()['id']}", headers=org.technician.headers).status_code == 204
    assert len([p for p in isolated_storage.root.rglob("*") if p.is_file()]) == 1

    act(org, org.manager, request["id"], "reject", {"reason": "Doublon"})
    response = _attach(org, org.technician, request["id"])
    assert response.status_code == 409 and response.json()["code"] == "maintenance_request_closed"
    assert len([p for p in isolated_storage.root.rglob("*") if p.is_file()]) == 1


def test_attachments_are_tenant_isolated(org, other_org):
    theirs = submit(other_org)
    attachment = _attach(other_org, other_org.technician, theirs["id"]).json()
    mine = submit(org)
    for request_id in (theirs["id"], mine["id"]):
        url = org.url(f"/maintenance-requests/{request_id}/attachments/{attachment['id']}/content")
        assert org.admin.client.get(url, headers=org.admin.headers).status_code == 404


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer nope"}])
def test_anonymous_attachment_upload_is_refused(client, headers):
    import uuid

    url = f"/api/v1/companies/{uuid.uuid4()}/maintenance-requests/{uuid.uuid4()}/attachments"
    response = client.post(url, headers=headers, files={"file": ("a.png", PNG, "image/png")})
    assert response.status_code == 401
