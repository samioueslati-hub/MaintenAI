"""Dashboard KPIs, CSV exports and equipment downtime events."""

from __future__ import annotations

import csv
import io
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text

from tests.api.conftest import make_equipment

NOW = datetime.now(UTC)


def iso(delta: timedelta) -> str:
    return (NOW + delta).isoformat()


def new_wo(org, equipment, **body):
    response = org.manager.client.post(org.url("/work-orders"), headers=org.manager.headers,
                                       json={"equipment_id": equipment["id"], "title": "Panne", **body})
    assert response.status_code == 201, response.text
    return response.json()


def set_times(engine, wo_id, **columns):
    """Backdates test work orders (lifecycle timestamps are set by the API at 'now')."""
    sets = ", ".join(f"{k} = :{k}" for k in columns)
    with engine.begin() as conn:
        conn.execute(text(f"UPDATE work_orders SET {sets} WHERE id = :id"), {"id": wo_id, **columns})


def run(org, wo, *statuses):
    for s in statuses:
        body = {"status": s, **({"completion_summary": "OK"} if s == "completed" else {})}
        response = org.manager.client.post(org.url(f"/work-orders/{wo['id']}/status"), headers=org.manager.headers,
                                           json=body)
        assert response.status_code == 200, response.text


def dashboard(org, actor=None, **params):
    actor = actor or org.viewer
    return actor.client.get(org.url("/dashboard"), headers=actor.headers, params=params)


def test_empty_dashboard_and_period(org):
    body = dashboard(org).json()
    period = body["period"]
    assert period["timezone"] == "Africa/Tunis"
    assert (date.fromisoformat(period["to"]) - date.fromisoformat(period["from"])).days == 29
    assert body["work_orders"]["open_total"] == 0 and body["reliability"]["mttr_hours"] is None
    assert body["preventive"]["compliance_percent"] is None and body["reliability"]["availability_percent"] is None
    assert float(body["costs"]["total_cost"]) == 0
    assert body["top_equipment"] == [] and body["technicians"] == []

    explicit = dashboard(org, **{"from": "2026-01-01", "to": "2026-01-31"}).json()["period"]
    assert explicit["from"] == "2026-01-01" and explicit["to"] == "2026-01-31"
    assert explicit["starts_at"].startswith("2025-12-31T23:00:00")  # midnight in Tunis (UTC+1)
    for params in ({"from": "2026-02-01", "to": "2026-01-01"}, {"from": "2024-01-01", "to": "2026-01-01"}):
        response = dashboard(org, **params)
        assert response.status_code == 422 and response.json()["code"] == "invalid_period"
    assert dashboard(org, **{"from": "not-a-date"}).status_code == 422


def test_dashboard_figures(org, superuser_engine):
    e1, e2 = make_equipment(org), make_equipment(org)
    tech = org.technician.membership_id

    # Corrective: created -10h, started -8h, completed -4h -> MTTR 4 h, response 2 h.
    done = new_wo(org, e1, assignee_membership_ids=[tech])
    run(org, done, "in_progress")
    intervention = org.manager.client.post(
        org.url(f"/work-orders/{done['id']}/interventions"), headers=org.manager.headers,
        json={"work_performed": "Réparation", "started_at": iso(timedelta(hours=-7)),
              "completed_at": iso(timedelta(hours=-5)), "performed_by_membership_id": tech,
              "labor_cost": "80.00", "other_cost": "5.50"}).json()
    part = org.manager.client.post(org.url("/spare-parts"), headers=org.manager.headers,
                                   json={"part_number": "P-1", "name": "Joint", "unit_cost": "10.00",
                                         "minimum_stock": 5, "opening_quantity": 6}).json()
    org.manager.client.post(org.url(f"/work-orders/{done['id']}/interventions/{intervention['id']}/parts"),
                            headers=org.manager.headers, json={"spare_part_id": part["id"], "quantity": 2})
    run(org, done, "completed")
    set_times(superuser_engine, done["id"], created_at=NOW - timedelta(hours=10),
              started_at=NOW - timedelta(hours=8), completed_at=NOW - timedelta(hours=4))

    # A second failure on e1, open and overdue; one on e2.
    new_wo(org, e1, due_at=iso(timedelta(hours=-1)))
    new_wo(org, e2)
    # Preventive: one done on time, one overdue and open, one cancelled (excluded).
    on_time = new_wo(org, e2, work_type="preventive", due_at=iso(timedelta(hours=-2)))
    run(org, on_time, "in_progress", "completed")
    set_times(superuser_engine, on_time["id"], created_at=NOW - timedelta(hours=5),
              started_at=NOW - timedelta(hours=4), completed_at=NOW - timedelta(hours=3))
    new_wo(org, e2, work_type="preventive", due_at=iso(timedelta(hours=-2)))
    cancelled = new_wo(org, e2, work_type="preventive", due_at=iso(timedelta(hours=-2)))
    org.manager.client.post(org.url(f"/work-orders/{cancelled['id']}/status"), headers=org.manager.headers,
                            json={"status": "cancelled", "note": "Doublon"})

    # Downtime on e1: 2 h unplanned, plus 1 h planned on e2.
    for equipment, start, end, planned in ((e1, -6, -4, False), (e2, -3, -2, True)):
        response = org.manager.client.post(org.url(f"/equipment/{equipment['id']}/downtime"),
                                           headers=org.manager.headers,
                                           json={"started_at": iso(timedelta(hours=start)),
                                                 "ended_at": iso(timedelta(hours=end)), "is_planned": planned})
        assert response.status_code == 201, response.text

    body = dashboard(org).json()
    wo = body["work_orders"]
    assert wo["open_by_status"]["pending"] == 3 and wo["open_total"] == 3 and wo["overdue"] == 2
    assert wo["created"] == 6 and wo["completed"] == 2 and wo["cancelled"] == 1

    pm = body["preventive"]
    assert (pm["due"], pm["completed_on_time"], pm["compliance_percent"], pm["open_overdue"]) == (2, 1, 50.0, 1)

    rel = body["reliability"]
    assert rel["corrective_created"] == 3 and rel["corrective_completed"] == 1
    assert rel["mttr_hours"] == pytest.approx(4, abs=0.01)
    assert rel["mean_response_hours"] == pytest.approx(2, abs=0.01)
    assert rel["downtime_hours"] == pytest.approx(3, abs=0.01)
    assert rel["unplanned_downtime_hours"] == pytest.approx(2, abs=0.01)
    assert rel["active_equipment"] == 2
    assert 0 < rel["availability_percent"] < 100 and rel["mtbf_hours"] > 0

    assert body["costs"] == {"interventions": 1, "labor_minutes": 120, "labor_cost": "80.00",
                             "other_cost": "5.50", "parts_cost": "20.00", "total_cost": "105.50"}
    assert body["inventory"] == {"active_parts": 1, "low_stock": 1, "stock_value": "40.00"}
    top = body["top_equipment"]
    assert [(t["id"], t["corrective_work_orders"]) for t in top] == [(e1["id"], 2), (e2["id"], 1)]
    assert top[0]["downtime_hours"] == pytest.approx(2, abs=0.01)
    techs = {t["technician"]["membership_id"]: t for t in body["technicians"]}
    assert techs[tech]["completed"] == 1 and techs[tech]["labor_minutes"] == 120

    # A period in the past sees none of the flows but the same snapshot.
    past = dashboard(org, **{"from": "2025-01-01", "to": "2025-01-31"}).json()
    assert past["work_orders"]["created"] == 0 and past["work_orders"]["open_total"] == 3
    assert past["reliability"]["downtime_hours"] == 0


def test_permissions(org):
    assert dashboard(org, actor=org.technician).status_code == 403
    assert dashboard(org, actor=org.manager).status_code == 200
    for path in ("work-orders", "interventions", "spare-parts", "inventory-transactions"):
        url = org.url(f"/reports/{path}.csv")
        assert org.viewer.client.get(url, headers=org.viewer.headers).status_code == 403  # no report.export
        assert org.technician.client.get(url, headers=org.technician.headers).status_code == 403
        assert org.manager.client.get(url, headers=org.manager.headers).status_code == 200


def read_csv(response) -> list[list[str]]:
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["content-disposition"].startswith("attachment; filename=")
    assert response.content.startswith("﻿".encode())
    return list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))


def test_csv_exports(org, superuser_engine):
    equipment = make_equipment(org)
    wo = new_wo(org, equipment, title='=HYPERLINK("http://evil.example","x")',
                assignee_membership_ids=[org.technician.membership_id])
    org.manager.client.post(org.url(f"/work-orders/{wo['id']}/status"), headers=org.manager.headers,
                            json={"status": "in_progress"})
    org.manager.client.post(org.url(f"/work-orders/{wo['id']}/interventions"), headers=org.manager.headers,
                            json={"work_performed": "@SUM(1)", "started_at": iso(timedelta(hours=-1)),
                                  "labor_cost": "30.00"})
    part = org.manager.client.post(org.url("/spare-parts"), headers=org.manager.headers,
                                   json={"part_number": "Z-9", "name": "+Courroie", "opening_quantity": 4,
                                         "unit_cost": "2.50"}).json()
    org.manager.client.post(org.url(f"/spare-parts/{part['id']}/transactions"), headers=org.manager.headers,
                            json={"transaction_type": "adjustment", "quantity": -1, "note": "-casse"})
    get = lambda path, **p: org.manager.client.get(org.url(f"/reports/{path}.csv"),
                                                   headers=org.manager.headers, params=p)

    rows = read_csv(get("work-orders"))
    assert rows[0][:3] == ["reference", "title", "asset_code"] and len(rows) == 2
    row = dict(zip(rows[0], rows[1], strict=True))
    assert row["title"].startswith("'=HYPERLINK") and row["labor_cost"] == "30.00"
    assert row["assignees"] and row["status"] == "in_progress"

    rows = read_csv(get("interventions"))
    assert dict(zip(rows[0], rows[1], strict=True))["work_performed"] == "'@SUM(1)"

    rows = read_csv(get("spare-parts"))
    row = dict(zip(rows[0], rows[1], strict=True))
    assert row["name"] == "'+Courroie" and row["quantity_on_hand"] == "3" and row["stock_value"] == "7.50"

    rows = read_csv(get("inventory-transactions"))
    ledger = [dict(zip(rows[0], r, strict=True)) for r in rows[1:]]
    assert [(r["transaction_type"], r["quantity_change"]) for r in ledger] == [
        ("opening_balance", "4"), ("adjustment", "-1")]  # numbers stay numeric
    assert ledger[1]["note"] == "'-casse"

    assert len(read_csv(get("work-orders", **{"from": "2025-01-01", "to": "2025-01-31"}))) == 1  # header only
    assert get("work-orders", **{"from": "2026-02-01", "to": "2026-01-01"}).status_code == 422
    with superuser_engine.connect() as conn:
        exported = conn.execute(text("SELECT changes->>'report' FROM audit_logs WHERE action = 'report.exported' "
                                     "AND company_id = :c"), {"c": org.company_id}).scalars().all()
    assert set(exported) == {"work-orders", "interventions", "spare-parts", "inventory-transactions"}


def test_reports_are_tenant_scoped(org, other_org):
    theirs = make_equipment(other_org)
    new_wo(other_org, theirs, title="Secret")
    other_org.manager.client.post(other_org.url("/spare-parts"), headers=other_org.manager.headers,
                                  json={"part_number": "S-1", "name": "Secret", "opening_quantity": 1})
    body = dashboard(org).json()
    assert body["work_orders"]["created"] == 0 and body["inventory"]["active_parts"] == 0
    for path in ("work-orders", "spare-parts", "inventory-transactions"):
        rows = read_csv(org.manager.client.get(org.url(f"/reports/{path}.csv"), headers=org.manager.headers))
        assert len(rows) == 1, path
    # Another company's id in the URL is refused before any query runs.
    response = org.manager.client.get(other_org.url("/dashboard"), headers=org.manager.headers)
    assert response.status_code == 403


def test_downtime_events(org, other_org):
    equipment, other = make_equipment(org), make_equipment(org)
    url = org.url(f"/equipment/{equipment['id']}/downtime")
    post = lambda **b: org.manager.client.post(url, headers=org.manager.headers, json=b)

    first = post(started_at=iso(timedelta(hours=-5)), ended_at=iso(timedelta(hours=-3)), reason="Moteur")
    assert first.status_code == 201 and first.json()["duration_minutes"] == 120
    overlap = post(started_at=iso(timedelta(hours=-4)))
    assert overlap.status_code == 409 and overlap.json()["code"] == "downtime_overlap"
    ongoing = post(started_at=iso(timedelta(hours=-1)))
    assert ongoing.json()["is_ongoing"] is True and ongoing.json()["duration_minutes"] >= 59
    assert post(started_at=iso(timedelta(hours=2))).json()["code"] == "invalid_downtime"
    assert post(started_at=iso(timedelta(hours=-9)), ended_at=iso(timedelta(hours=-10))).status_code == 422

    wo_elsewhere = new_wo(org, other)
    response = post(started_at=iso(timedelta(hours=-20)), ended_at=iso(timedelta(hours=-19)),
                    work_order_id=wo_elsewhere["id"])
    assert response.status_code == 422 and response.json()["code"] == "invalid_work_order"

    ended = org.manager.client.patch(f"{url}/{ongoing.json()['id']}", headers=org.manager.headers,
                                     json={"ended_at": iso(timedelta(minutes=-1))})
    assert ended.status_code == 200 and ended.json()["is_ongoing"] is False
    listing = org.viewer.client.get(url, headers=org.viewer.headers).json()
    assert listing["total"] == 2 and listing["items"][0]["id"] == ongoing.json()["id"]

    assert org.technician.client.post(url, headers=org.technician.headers,
                                      json={"started_at": iso(timedelta(hours=-30))}).status_code == 403
    # Another tenant's equipment / event ids do not resolve.
    their_eq = make_equipment(other_org)
    assert org.manager.client.get(org.url(f"/equipment/{their_eq['id']}/downtime"),
                                  headers=org.manager.headers).status_code == 404
    response = org.manager.client.patch(org.url(f"/equipment/{other['id']}/downtime/{first.json()['id']}"),
                                        headers=org.manager.headers, json={"reason": "x"})
    assert response.status_code == 404 and response.json()["code"] == "downtime_not_found"
