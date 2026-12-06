"""Work orders: lifecycle, assignment rules, checklist, comments, interventions, history."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from tests.api.conftest import make_equipment


def create_wo(org, actor=None, equipment=None, **fields):
    actor = actor or org.manager
    equipment = equipment or make_equipment(org)
    body = {"equipment_id": equipment["id"], "title": "Remplacer roulement", **fields}
    response = actor.client.post(org.url("/work-orders"), headers=actor.headers, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def assigned_wo(org, **fields):
    return create_wo(org, assignee_membership_ids=[org.technician.membership_id], **fields)


def set_status(org, actor, wo_id, status, **extra):
    return actor.client.post(org.url(f"/work-orders/{wo_id}/status"), headers=actor.headers,
                             json={"status": status, **extra})


def iso(dt: datetime) -> str:
    return dt.isoformat()


NOW = datetime.now(UTC)


def test_create_with_tasks_and_assignee(org, superuser_engine):
    wo = assigned_wo(org, tasks=[{"description": "Consigner"}, {"description": "Démonter"}], priority="high")
    assert wo["reference"].startswith("WO-") and wo["status"] == "assigned" and wo["work_type"] == "corrective"
    assert [a["membership_id"] for a in wo["assignees"]] == [org.technician.membership_id]
    assert wo["assignees"][0]["assigned_by"]["membership_id"] == org.manager.membership_id
    assert wo["task_count"] == 2 and wo["tasks_completed"] == 0
    assert [t["sequence_number"] for t in wo["tasks"]] == [1, 2]
    assert wo["created_by"]["membership_id"] == org.manager.membership_id
    assert [h["to_status"] for h in wo["status_history"]] == ["assigned"]
    with superuser_engine.connect() as conn:
        kinds = conn.execute(text("SELECT type FROM notifications WHERE membership_id = :m"),
                             {"m": org.technician.membership_id}).scalars().all()
    assert kinds == ["work_order_assigned"]


def test_full_lifecycle_by_the_assigned_technician(org, superuser_engine):
    wo = assigned_wo(org)
    tech = org.technician
    started = set_status(org, tech, wo["id"], "in_progress").json()
    assert started["status"] == "in_progress" and started["started_at"]
    assert set_status(org, tech, wo["id"], "on_hold", note="Attente pièce").json()["status"] == "on_hold"
    assert set_status(org, tech, wo["id"], "in_progress").json()["started_at"] == started["started_at"]
    assert set_status(org, tech, wo["id"], "completed").status_code == 422  # summary required
    done = set_status(org, tech, wo["id"], "completed", completion_summary="Roulement remplacé").json()
    assert done["status"] == "completed" and done["completed_at"] and done["completion_summary"]
    history = done["status_history"]
    assert [h["to_status"] for h in history] == ["assigned", "in_progress", "on_hold", "in_progress", "completed"]
    assert history[2]["note"] == "Attente pièce" and history[2]["changed_by"]["membership_id"] == tech.membership_id
    with superuser_engine.connect() as conn:
        kinds = conn.execute(text("SELECT type FROM notifications WHERE membership_id = :m"),
                             {"m": org.manager.membership_id}).scalars().all()
    assert "work_order_completed" in kinds  # the creator is told
    response = set_status(org, org.manager, wo["id"], "in_progress")
    assert response.status_code == 409 and response.json()["code"] == "invalid_status_transition"
    response = org.manager.client.patch(org.url(f"/work-orders/{wo['id']}"), headers=org.manager.headers,
                                        json={"title": "x"})
    assert response.status_code == 409 and response.json()["code"] == "work_order_closed"


def test_unassigned_technicians_cannot_work_on_it(org):
    wo = create_wo(org, tasks=[{"description": "Vérifier"}])
    tech = org.technician
    response = set_status(org, tech, wo["id"], "in_progress")
    assert response.status_code == 403 and response.json()["code"] == "work_order_not_assigned"
    task = wo["tasks"][0]
    response = tech.client.patch(org.url(f"/work-orders/{wo['id']}/tasks/{task['id']}"), headers=tech.headers,
                                 json={"is_completed": True})
    assert response.status_code == 403
    response = tech.client.post(org.url(f"/work-orders/{wo['id']}/interventions"), headers=tech.headers,
                                json={"work_performed": "x", "started_at": iso(NOW - timedelta(hours=1))})
    assert response.status_code == 403
    response = tech.client.post(org.url(f"/work-orders/{wo['id']}/comments"), headers=tech.headers,
                                json={"body": "Je peux ?"})
    assert response.status_code == 403
    # The viewer cannot do anything either.
    response = set_status(org, org.viewer, wo["id"], "in_progress")
    assert response.status_code == 403 and response.json()["code"] == "permission_denied"


def test_database_blocks_unassigned_updates(org, sf):
    """Defence in depth: the RLS policy rejects the UPDATE even if the API check were skipped."""
    from app.db.tenant import tenant_session
    from app.models import WorkOrder

    wo = create_wo(org)
    with tenant_session(org.technician.user_id, org.company_id, session_factory=sf) as db:
        updated = db.execute(text("UPDATE work_orders SET status = 'in_progress' WHERE id = :i"),
                             {"i": wo["id"]}).rowcount
        assert updated == 0
        assert db.get(WorkOrder, wo["id"]).status == "pending"


def test_cancel_and_invalid_transitions(org):
    wo = assigned_wo(org)
    response = set_status(org, org.technician, wo["id"], "cancelled", note="Inutile")
    assert response.status_code == 403
    assert set_status(org, org.manager, wo["id"], "cancelled").status_code == 422  # reason required
    response = set_status(org, org.manager, wo["id"], "completed", completion_summary="x")
    assert response.status_code == 409 and response.json()["code"] == "invalid_status_transition"
    cancelled = set_status(org, org.manager, wo["id"], "cancelled", note="Doublon").json()
    assert cancelled["status"] == "cancelled" and cancelled["cancelled_at"]
    assert cancelled["status_history"][-1]["note"] == "Doublon"


def test_assignment_rules(org, other_org):
    wo = create_wo(org)
    url = org.url(f"/work-orders/{wo['id']}/assignments")
    for member, code in ((org.viewer, "invalid_assignee"), (other_org.technician, "invalid_assignee")):
        response = org.manager.client.post(url, headers=org.manager.headers, json={"membership_id": member.membership_id})
        assert response.status_code == 422 and response.json()["code"] == code
    response = org.technician.client.post(url, headers=org.technician.headers,
                                          json={"membership_id": org.technician.membership_id})
    assert response.status_code == 403  # technicians cannot assign (themselves included)
    assigned = org.manager.client.post(url, headers=org.manager.headers,
                                       json={"membership_id": org.technician.membership_id}).json()
    assert assigned["status"] == "assigned"
    again = org.manager.client.post(url, headers=org.manager.headers, json={"membership_id": org.technician.membership_id})
    assert again.status_code == 409 and again.json()["code"] == "already_assigned"
    removed = org.manager.client.delete(f"{url}/{org.technician.membership_id}", headers=org.manager.headers).json()
    assert removed["status"] == "pending" and removed["assignees"] == []
    assert [h["to_status"] for h in removed["status_history"]] == ["pending", "assigned", "pending"]
    response = org.manager.client.delete(f"{url}/{org.technician.membership_id}", headers=org.manager.headers)
    assert response.status_code == 404


def test_disabled_members_cannot_be_assigned(org):
    tech2 = org.join(org.roles["technician"], "tech2")
    org.admin.client.patch(org.url(f"/members/{tech2.membership_id}"), headers=org.admin.headers,
                           json={"status": "disabled"})
    response = org.manager.client.post(org.url("/work-orders"), headers=org.manager.headers,
                                       json={"equipment_id": make_equipment(org)["id"], "title": "x",
                                             "assignee_membership_ids": [tech2.membership_id]})
    assert response.status_code == 422 and response.json()["code"] == "invalid_assignee"


def test_checklist(org):
    wo = assigned_wo(org, tasks=[{"description": "Consigner"}])
    tech, base = org.technician, org.url(f"/work-orders/{wo['id']}/tasks")
    task_url = f"{base}/{wo['tasks'][0]['id']}"
    response = tech.client.patch(task_url, headers=tech.headers, json={"is_completed": True})
    assert response.status_code == 409 and response.json()["code"] == "work_order_not_in_progress"
    set_status(org, tech, wo["id"], "in_progress")
    ticked = tech.client.patch(task_url, headers=tech.headers, json={"is_completed": True, "notes": "OK"}).json()
    assert ticked["is_completed"] and ticked["completed_by"]["membership_id"] == tech.membership_id
    assert tech.client.patch(task_url, headers=tech.headers, json={"description": "x"}).status_code == 403
    assert tech.client.post(base, headers=tech.headers, json={"description": "x"}).status_code == 403
    added = org.manager.client.post(base, headers=org.manager.headers, json={"description": "Graisser"}).json()
    assert added["sequence_number"] == 2 and not added["from_plan"]
    assert org.manager.client.delete(f"{base}/{added['id']}", headers=org.manager.headers).status_code == 204
    detail = org.viewer.client.get(org.url(f"/work-orders/{wo['id']}"), headers=org.viewer.headers).json()
    assert detail["task_count"] == 1 and detail["tasks_completed"] == 1
    unticked = tech.client.patch(task_url, headers=tech.headers, json={"is_completed": False}).json()
    assert not unticked["is_completed"] and unticked["completed_at"] is None


def test_comments(org):
    wo = assigned_wo(org)
    base = org.url(f"/work-orders/{wo['id']}/comments")
    comment = org.technician.client.post(base, headers=org.technician.headers, json={"body": "Pièce commandée"})
    assert comment.status_code == 201 and comment.json()["author"]["membership_id"] == org.technician.membership_id
    assert org.viewer.client.post(base, headers=org.viewer.headers, json={"body": "x"}).status_code == 403
    assert org.manager.client.post(base, headers=org.manager.headers, json={"body": "Merci"}).status_code == 201
    url = f"{base}/{comment.json()['id']}"
    response = org.manager.client.patch(url, headers=org.manager.headers, json={"body": "x"})
    assert response.status_code == 403 and response.json()["code"] == "not_comment_author"
    assert org.technician.client.patch(url, headers=org.technician.headers,
                                       json={"body": "Pièce reçue"}).json()["body"] == "Pièce reçue"
    listed = org.viewer.client.get(base, headers=org.viewer.headers).json()
    assert [c["body"] for c in listed] == ["Pièce reçue", "Merci"]


def test_interventions(org):
    wo = assigned_wo(org)
    tech, base = org.technician, org.url(f"/work-orders/{wo['id']}/interventions")
    body = {"work_performed": "Remplacement du roulement", "failure_symptoms": "Vibrations",
            "root_cause": "Usure", "started_at": iso(NOW - timedelta(hours=2)),
            "completed_at": iso(NOW - timedelta(minutes=30)), "labor_cost": "45.50"}
    response = tech.client.post(base, headers=tech.headers, json=body)
    assert response.status_code == 409 and response.json()["code"] == "work_order_not_in_progress"
    set_status(org, tech, wo["id"], "in_progress")
    recorded = tech.client.post(base, headers=tech.headers, json=body)
    assert recorded.status_code == 201, recorded.text
    intervention = recorded.json()
    assert intervention["labor_minutes"] == 90 and intervention["labor_cost"] == "45.50"
    assert intervention["parts_cost"] == "0" and intervention["performed_by"]["membership_id"] == tech.membership_id

    future = {**body, "started_at": iso(NOW + timedelta(hours=1)), "completed_at": None}
    response = tech.client.post(base, headers=tech.headers, json=future)
    assert response.status_code == 422 and response.json()["code"] == "timestamp_in_future"
    backwards = {**body, "completed_at": iso(NOW - timedelta(hours=3))}
    assert tech.client.post(base, headers=tech.headers, json=backwards).status_code == 422
    assert tech.client.post(base, headers=tech.headers, json={**body, "labor_cost": "-1"}).status_code == 422

    tech2 = org.join(org.roles["technician"], "tech2")
    for_other = {**body, "performed_by_membership_id": tech2.membership_id}
    assert tech.client.post(base, headers=tech.headers, json=for_other).status_code == 403
    by_manager = org.manager.client.post(base, headers=org.manager.headers, json=for_other)
    assert by_manager.status_code == 201 and by_manager.json()["performed_by"]["membership_id"] == tech2.membership_id

    url = f"{base}/{intervention['id']}"
    corrected = tech.client.patch(url, headers=tech.headers, json={"completed_at": iso(NOW - timedelta(hours=1))})
    assert corrected.json()["labor_minutes"] == 60
    org.manager.client.post(org.url(f"/work-orders/{wo['id']}/assignments"), headers=org.manager.headers,
                            json={"membership_id": tech2.membership_id})
    response = tech2.client.patch(url, headers=tech2.headers, json={"root_cause": "x"})
    assert response.status_code == 403 and response.json()["code"] == "not_intervention_author"

    set_status(org, tech, wo["id"], "completed", completion_summary="Fait")
    response = tech.client.patch(url, headers=tech.headers, json={"root_cause": "x"})
    assert response.status_code == 409 and response.json()["code"] == "work_order_closed"
    assert len(org.viewer.client.get(base, headers=org.viewer.headers).json()) == 2
    assert org.viewer.client.post(base, headers=org.viewer.headers, json=body).status_code == 403


def test_equipment_history(org):
    equipment = make_equipment(org)
    wo = assigned_wo(org, equipment=equipment)
    set_status(org, org.technician, wo["id"], "in_progress")
    org.technician.client.post(org.url(f"/work-orders/{wo['id']}/interventions"), headers=org.technician.headers,
                               json={"work_performed": "Graissage", "started_at": iso(NOW - timedelta(hours=1)),
                                     "labor_minutes": 40, "labor_cost": "20", "other_cost": "5.25"})
    set_status(org, org.technician, wo["id"], "completed", completion_summary="OK")
    create_wo(org, equipment=equipment, title="Inspection", work_type="preventive")
    create_wo(org)  # other equipment

    org.admin.client.post(org.url(f"/equipment/{equipment['id']}/archive"), headers=org.admin.headers)
    url = org.url(f"/equipment/{equipment['id']}/history")
    history = org.viewer.client.get(url, headers=org.viewer.headers)
    assert history.status_code == 200, history.text
    body = history.json()
    assert body["equipment"]["archived"] is True
    totals = body["totals"]
    assert totals["work_orders"] == 2 and totals["completed"] == 1 and totals["preventive"] == 1
    assert totals["interventions"] == 1 and totals["labor_minutes"] == 40
    assert totals["labor_cost"] == "20.00" and totals["other_cost"] == "5.25"
    completed = next(item for item in body["items"] if item["work_order_id"] == wo["id"])
    assert completed["interventions"] == 1 and completed["completion_summary"] == "OK"
    assert [t["membership_id"] for t in completed["technicians"]] == [org.technician.membership_id]
    assert body["items"][0]["work_order_id"] != wo["id"]  # newest activity first: the open inspection

    page = org.viewer.client.get(url, headers=org.viewer.headers, params={"limit": 1, "offset": 1}).json()
    assert page["total"] == 2 and [i["work_order_id"] for i in page["items"]] == [wo["id"]]


def test_list_filters(org):
    equipment = make_equipment(org)
    mine = assigned_wo(org, equipment=equipment, title="Pompe", due_at=iso(NOW - timedelta(days=1)))
    other = create_wo(org, title="Convoyeur", due_at=iso(NOW + timedelta(days=3)), priority="low")
    url = org.url("/work-orders")

    def ids(**params):
        response = org.technician.client.get(url, headers=org.technician.headers, params=params)
        assert response.status_code == 200, response.text
        return {w["id"] for w in response.json()["items"]}

    assert ids(mine=True) == {mine["id"]}
    assert ids(assigned_to=org.technician.membership_id) == {mine["id"]}
    assert ids(overdue=True) == {mine["id"]} and ids(overdue=False) == {other["id"]}
    assert ids(equipment_id=equipment["id"]) == {mine["id"]}
    assert ids(search="convoy") == {other["id"]} and ids(priority="low") == {other["id"]}
    assert ids(status="assigned") == {mine["id"]} and ids(status="pending") == {other["id"]}
    listed = org.technician.client.get(url, headers=org.technician.headers, params={"mine": True}).json()
    assert listed["items"][0]["is_overdue"] is True


def test_tenant_isolation(org, other_org):
    theirs = create_wo(other_org)
    for method, suffix, body in (("get", "", None), ("post", "/status", {"status": "in_progress"}),
                                 ("post", "/assignments", {"membership_id": org.technician.membership_id}),
                                 ("get", "/tasks", None), ("get", "/interventions", None)):
        response = getattr(org.manager.client, method)(org.url(f"/work-orders/{theirs['id']}{suffix}"),
                                                       headers=org.manager.headers, **({"json": body} if body else {}))
        assert response.status_code == 404, (method, suffix)
    response = org.manager.client.post(org.url("/work-orders"), headers=org.manager.headers,
                                       json={"equipment_id": theirs["equipment"]["id"], "title": "x"})
    assert response.status_code == 422 and response.json()["code"] == "invalid_equipment"


@pytest.mark.parametrize("who", ["technician", "viewer"])
def test_creation_permissions(org, who):
    actor = getattr(org, who)
    response = actor.client.post(org.url("/work-orders"), headers=actor.headers,
                                 json={"equipment_id": make_equipment(org)["id"], "title": "x"})
    assert response.status_code == 403


def test_assigning_on_creation_needs_assign_permission(org, superuser_engine):
    """A custom role with work_order.create but not work_order.assign."""
    role = org.admin.client.post(org.url("/roles"), headers=org.admin.headers,
                                 json={"name": "Planner", "permissions": ["work_order.create", "work_order.view",
                                                                          "equipment.view"]}).json()
    planner = org.join(role["id"], "planner")
    equipment = make_equipment(org)
    response = planner.client.post(org.url("/work-orders"), headers=planner.headers,
                                   json={"equipment_id": equipment["id"], "title": "x",
                                         "assignee_membership_ids": [org.technician.membership_id]})
    assert response.status_code == 403
    assert planner.client.post(org.url("/work-orders"), headers=planner.headers,
                               json={"equipment_id": equipment["id"], "title": "x"}).status_code == 201
