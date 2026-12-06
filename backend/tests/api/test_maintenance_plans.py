"""Preventive plans: CRUD, validation, generation (idempotent, snapshot, catch-up), permissions."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import text

from tests.api.conftest import make_equipment


@pytest.fixture
def today(superuser_engine) -> date:
    """Today in the company time zone (Africa/Tunis by default)."""
    with superuser_engine.connect() as conn:
        return conn.execute(text("SELECT (now() AT TIME ZONE 'Africa/Tunis')::date")).scalar_one()


def create_plan(org, actor=None, equipment=None, **fields):
    actor = actor or org.manager
    equipment = equipment or make_equipment(org)
    body = {"equipment_id": equipment["id"], "name": "Graissage mensuel", "frequency": "monthly",
            "start_date": "2026-01-15", **fields}
    response = actor.client.post(org.url("/maintenance-plans"), headers=actor.headers, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def generate(org, plan_id, actor=None, **body):
    actor = actor or org.manager
    return actor.client.post(org.url(f"/maintenance-plans/{plan_id}/generate"), headers=actor.headers, json=body)


def generate_due(org, actor=None, **body):
    actor = actor or org.manager
    return actor.client.post(org.url("/maintenance-plans/generate-due"), headers=actor.headers, json=body)


def test_create_defaults_and_validation(org, today):
    plan = create_plan(org, frequency="weekly", start_date=str(today - timedelta(days=10)),
                       tasks=[{"description": "Graisser"}, {"description": "Contrôler le niveau"}],
                       assigned_membership_id=org.technician.membership_id)
    expected = today - timedelta(days=10) + timedelta(days=14)  # first weekly occurrence on/after today
    assert plan["next_due_date"] == str(expected)
    assert plan["is_active"] and plan["work_order_count"] == 0
    assert [t["sequence_number"] for t in plan["tasks"]] == [1, 2]
    assert plan["assigned_to"]["membership_id"] == org.technician.membership_id

    equipment = make_equipment(org)
    base = {"equipment_id": equipment["id"], "name": "x", "frequency": "monthly", "start_date": "2026-01-15"}
    url = org.url("/maintenance-plans")
    response = org.manager.client.post(url, headers=org.manager.headers, json={**base, "next_due_date": "2026-02-16"})
    assert response.status_code == 422 and response.json()["code"] == "not_a_plan_occurrence"
    assert org.manager.client.post(url, headers=org.manager.headers,
                                   json={**base, "next_due_date": "2026-01-01"}).status_code == 422
    response = org.manager.client.post(url, headers=org.manager.headers,
                                       json={**base, "assigned_membership_id": org.viewer.membership_id})
    assert response.status_code == 422 and response.json()["code"] == "invalid_assignee"
    assert org.manager.client.post(url, headers=org.manager.headers,
                                   json={**base, "interval_value": 0}).status_code == 422
    org.admin.client.post(org.url(f"/equipment/{equipment['id']}/archive"), headers=org.admin.headers)
    response = org.manager.client.post(url, headers=org.manager.headers, json=base)
    assert response.status_code == 422 and response.json()["code"] == "invalid_equipment"


def test_generate_snapshots_and_is_idempotent(org, today, superuser_engine):
    start = today - timedelta(days=30)
    plan = create_plan(org, frequency="daily", interval_value=7, start_date=str(start),
                       next_due_date=str(start + timedelta(days=28)),
                       tasks=[{"description": "Graisser"}], assigned_membership_id=org.technician.membership_id)
    first = generate(org, plan["id"])
    assert first.status_code == 200, first.text
    item = first.json()["generated"][0]
    assert item["created"] and item["due_date"] == str(start + timedelta(days=28))
    assert first.json()["next_due_dates"][plan["id"]] == str(start + timedelta(days=35))

    wo = org.technician.client.get(org.url(f"/work-orders/{item['work_order_id']}"),
                                   headers=org.technician.headers).json()
    assert wo["work_type"] == "preventive" and wo["plan_id"] == plan["id"]
    assert wo["plan_due_date"] == item["due_date"] and wo["status"] == "assigned"
    assert [a["membership_id"] for a in wo["assignees"]] == [org.technician.membership_id]
    assert [(t["description"], t["from_plan"]) for t in wo["tasks"]] == [("Graisser", True)]
    with superuser_engine.connect() as conn:
        kinds = conn.execute(text("SELECT type FROM notifications WHERE membership_id = :m"),
                             {"m": org.technician.membership_id}).scalars().all()
    assert "preventive_maintenance_overdue" in kinds or "preventive_maintenance_due" in kinds

    again = generate(org, plan["id"], due_date=item["due_date"]).json()["generated"][0]
    assert again["work_order_id"] == item["work_order_id"] and again["created"] is False

    # Editing the plan's checklist never changes generated work orders.
    org.manager.client.put(org.url(f"/maintenance-plans/{plan['id']}/tasks"), headers=org.manager.headers,
                           json={"tasks": [{"description": "Nouveau"}]})
    wo = org.manager.client.get(org.url(f"/work-orders/{item['work_order_id']}"), headers=org.manager.headers).json()
    assert [t["description"] for t in wo["tasks"]] == ["Graisser"]
    detail = org.manager.client.get(org.url(f"/maintenance-plans/{plan['id']}"), headers=org.manager.headers).json()
    assert [t["description"] for t in detail["tasks"]] == ["Nouveau"] and detail["work_order_count"] == 1

    response = generate(org, plan["id"], due_date=str(start + timedelta(days=3)))
    assert response.status_code == 422 and response.json()["code"] == "not_a_plan_occurrence"
    response = generate(org, plan["id"], due_date=str(start + timedelta(days=70)))
    assert response.status_code == 422 and response.json()["code"] == "generation_horizon_exceeded"


def test_generate_due_catches_up_without_flooding(org, today):
    start = today - timedelta(days=70)  # 10 weekly occurrences are overdue
    plan = create_plan(org, frequency="weekly", start_date=str(start), next_due_date=str(start))
    other = create_plan(org, frequency="monthly", start_date=str(today + timedelta(days=5)))  # not due yet
    result = generate_due(org)
    assert result.status_code == 200, result.text
    body = result.json()
    dates = [g["due_date"] for g in body["generated"] if g["plan_id"] == plan["id"]]
    # The latest overdue occurrence, plus today's (today is an occurrence: 70 days = 10 weeks).
    assert dates == [str(today - timedelta(days=7)), str(today)]
    assert body["skipped_overdue"] == 9
    assert body["next_due_dates"][plan["id"]] == str(today + timedelta(days=7))
    assert other["id"] not in body["next_due_dates"]
    assert generate_due(org).json()["generated"] == []  # idempotent

    ahead = generate_due(org, through=str(today + timedelta(days=14))).json()
    assert [g["due_date"] for g in ahead["generated"] if g["plan_id"] == plan["id"]] == [
        str(today + timedelta(days=7)), str(today + timedelta(days=14))]
    assert [g["due_date"] for g in ahead["generated"] if g["plan_id"] == other["id"]] == [
        str(today + timedelta(days=5))]
    response = generate_due(org, through=str(today + timedelta(days=40)))
    assert response.status_code == 422 and response.json()["code"] == "generation_horizon_exceeded"


def test_inactive_plans_and_archived_equipment(org, today):
    plan = create_plan(org, frequency="daily", start_date=str(today - timedelta(days=3)),
                       next_due_date=str(today - timedelta(days=3)))
    deactivated = org.manager.client.post(org.url(f"/maintenance-plans/{plan['id']}/deactivate"),
                                          headers=org.manager.headers).json()
    assert deactivated["is_active"] is False
    response = generate(org, plan["id"])
    assert response.status_code == 409 and response.json()["code"] == "maintenance_plan_inactive"
    assert generate_due(org).json()["generated"] == []
    activated = org.manager.client.post(org.url(f"/maintenance-plans/{plan['id']}/activate"),
                                        headers=org.manager.headers).json()
    assert activated["next_due_date"] == str(today)  # resumes on the schedule, past days not owed

    equipment = make_equipment(org)
    archived_plan = create_plan(org, equipment=equipment, frequency="daily", start_date=str(today),
                                next_due_date=str(today))
    org.admin.client.post(org.url(f"/equipment/{equipment['id']}/archive"), headers=org.admin.headers)
    plans = {g["plan_id"] for g in generate_due(org).json()["generated"]}
    assert plan["id"] in plans and archived_plan["id"] not in plans
    response = generate(org, archived_plan["id"])
    assert response.status_code == 422 and response.json()["code"] == "invalid_equipment"


def test_delete_only_unused_plans(org, today):
    unused = create_plan(org)
    assert org.manager.client.delete(org.url(f"/maintenance-plans/{unused['id']}"),
                                     headers=org.manager.headers).status_code == 204
    used = create_plan(org, frequency="daily", start_date=str(today), next_due_date=str(today))
    generate(org, used["id"])
    response = org.manager.client.delete(org.url(f"/maintenance-plans/{used['id']}"), headers=org.manager.headers)
    assert response.status_code == 409 and response.json()["code"] == "maintenance_plan_in_use"


def test_schedule_changes(org):
    plan = create_plan(org, frequency="monthly", start_date="2026-01-15", next_due_date="2026-03-15")
    url = org.url(f"/maintenance-plans/{plan['id']}")
    weekly = org.manager.client.patch(url, headers=org.manager.headers, json={"frequency": "weekly"}).json()
    assert weekly["next_due_date"] == "2026-03-19"  # first weekly occurrence on/after 2026-03-15
    response = org.manager.client.patch(url, headers=org.manager.headers, json={"next_due_date": "2026-03-20"})
    assert response.status_code == 422
    moved = org.manager.client.patch(url, headers=org.manager.headers, json={"next_due_date": "2026-03-26"})
    assert moved.json()["next_due_date"] == "2026-03-26"
    unassigned = org.manager.client.patch(url, headers=org.manager.headers, json={"assigned_membership_id": None})
    assert unassigned.status_code == 200 and unassigned.json()["assigned_to"] is None


def test_permissions_and_isolation(org, other_org, today):
    plan = create_plan(org)
    tech = org.technician
    assert tech.client.get(org.url("/maintenance-plans"), headers=tech.headers).json()["total"] == 1
    equipment = make_equipment(org)
    response = tech.client.post(org.url("/maintenance-plans"), headers=tech.headers,
                                json={"equipment_id": equipment["id"], "name": "x", "frequency": "daily",
                                      "start_date": str(today)})
    assert response.status_code == 403
    assert generate(org, plan["id"], actor=tech).status_code == 403
    assert generate_due(org, actor=tech).status_code == 403
    assert tech.client.patch(org.url(f"/maintenance-plans/{plan['id']}"), headers=tech.headers,
                             json={"name": "x"}).status_code == 403

    theirs = create_plan(other_org)
    assert org.manager.client.get(org.url(f"/maintenance-plans/{theirs['id']}"),
                                  headers=org.manager.headers).status_code == 404
    assert generate(org, theirs["id"]).status_code == 404
    response = org.manager.client.post(org.url("/maintenance-plans"), headers=org.manager.headers,
                                       json={"equipment_id": theirs["equipment"]["id"], "name": "x",
                                             "frequency": "daily", "start_date": str(today)})
    assert response.status_code == 422


def test_list_filters(org, today):
    soon = create_plan(org, frequency="daily", start_date=str(today), next_due_date=str(today), name="Quotidien")
    later = create_plan(org, frequency="annually", start_date=str(today + timedelta(days=200)), name="Annuel")
    url = org.url("/maintenance-plans")
    listed = org.viewer.client.get(url, headers=org.viewer.headers).json()
    assert [p["id"] for p in listed["items"]] == [soon["id"], later["id"]]  # by next due date
    due = org.viewer.client.get(url, headers=org.viewer.headers, params={"due_before": str(today)}).json()
    assert [p["id"] for p in due["items"]] == [soon["id"]]
    found = org.viewer.client.get(url, headers=org.viewer.headers, params={"search": "annu"}).json()
    assert [p["id"] for p in found["items"]] == [later["id"]]
