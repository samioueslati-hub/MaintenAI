"""Spare parts, stock ledger, parts used on interventions, low-stock alerts, isolation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from tests.api.conftest import make_equipment

NOW = datetime.now(UTC)


def create_part(org, actor=None, **fields):
    actor = actor or org.manager
    body = {"part_number": f"RLT-{datetime.now().timestamp():.6f}"[-20:].replace(".", ""),
            "name": "Roulement 6204", "unit_cost": "12.50", "minimum_stock": 2, **fields}
    response = actor.client.post(org.url("/spare-parts"), headers=actor.headers, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def move(org, part_id, actor=None, **body):
    actor = actor or org.manager
    return actor.client.post(org.url(f"/spare-parts/{part_id}/transactions"), headers=actor.headers, json=body)


def working_intervention(org):
    """A work order assigned to the technician, started, with one intervention."""
    equipment = make_equipment(org)
    wo = org.manager.client.post(org.url("/work-orders"), headers=org.manager.headers,
                                 json={"equipment_id": equipment["id"], "title": "Remplacer roulement",
                                       "assignee_membership_ids": [org.technician.membership_id]}).json()
    org.technician.client.post(org.url(f"/work-orders/{wo['id']}/status"), headers=org.technician.headers,
                               json={"status": "in_progress"})
    intervention = org.technician.client.post(
        org.url(f"/work-orders/{wo['id']}/interventions"), headers=org.technician.headers,
        json={"work_performed": "Remplacement", "started_at": (NOW - timedelta(hours=1)).isoformat()}).json()
    return equipment, wo, intervention


def use(org, wo, intervention, part_id, quantity, actor=None):
    actor = actor or org.technician
    return actor.client.post(org.url(f"/work-orders/{wo['id']}/interventions/{intervention['id']}/parts"),
                             headers=actor.headers, json={"spare_part_id": part_id, "quantity": quantity})


def test_register_with_opening_balance(org, superuser_engine):
    part = create_part(org, part_number="RLT-6204", opening_quantity=10, storage_location="Armoire A")
    assert part["quantity_on_hand"] == 10 and part["stock_value"] == "125.00" and not part["is_low_stock"]
    ledger = org.viewer.client.get(org.url(f"/spare-parts/{part['id']}/transactions"),
                                   headers=org.viewer.headers).json()
    assert [(t["transaction_type"], t["quantity_change"], t["balance_after"]) for t in ledger["items"]] == [
        ("opening_balance", 10, 10)]
    duplicate = org.manager.client.post(org.url("/spare-parts"), headers=org.manager.headers,
                                        json={"part_number": "rlt-6204", "name": "x"})
    assert duplicate.status_code == 409 and duplicate.json()["code"] == "part_number_taken"
    response = move(org, part["id"], transaction_type="opening_balance", quantity=5)
    assert response.status_code == 409 and response.json()["code"] == "opening_balance_exists"


def test_ledger_movements(org):
    part = create_part(org, opening_quantity=5)
    pid = part["id"]
    receipt = move(org, pid, transaction_type="receipt", quantity=10, unit_cost="14.00", update_unit_cost=True)
    assert receipt.status_code == 201 and receipt.json()["balance_after"] == 15
    detail = org.manager.client.get(org.url(f"/spare-parts/{pid}"), headers=org.manager.headers).json()
    assert detail["unit_cost"] == "14.00" and detail["quantity_on_hand"] == 15
    assert move(org, pid, transaction_type="adjustment", quantity=-3).status_code == 422  # reason required
    adjusted = move(org, pid, transaction_type="adjustment", quantity=-3, note="Casse").json()
    assert adjusted["balance_after"] == 12 and adjusted["created_by"]["membership_id"] == org.manager.membership_id
    over = move(org, pid, transaction_type="adjustment", quantity=-13, note="Perte")
    assert over.status_code == 409 and over.json()["code"] == "insufficient_stock"
    for bad in ({"transaction_type": "receipt", "quantity": -1}, {"transaction_type": "receipt", "quantity": 0},
                {"transaction_type": "consumption", "quantity": 1},
                {"transaction_type": "receipt", "quantity": 1, "update_unit_cost": True}):
        assert move(org, pid, **bad).status_code == 422, bad
    ledger = org.manager.client.get(org.url(f"/spare-parts/{pid}/transactions"), headers=org.manager.headers).json()
    assert [t["balance_after"] for t in ledger["items"]] == [12, 15, 5]  # newest first


def test_permissions(org):
    part = create_part(org, opening_quantity=3)
    tech = org.technician
    assert tech.client.get(org.url("/spare-parts"), headers=tech.headers).json()["total"] == 1
    assert tech.client.post(org.url("/spare-parts"), headers=tech.headers,
                            json={"part_number": "X1", "name": "x"}).status_code == 403
    assert move(org, part["id"], actor=tech, transaction_type="receipt", quantity=1).status_code == 403
    assert tech.client.patch(org.url(f"/spare-parts/{part['id']}"), headers=tech.headers,
                             json={"name": "x"}).status_code == 403
    # Negative stock is an administrator decision (company.manage), not a manager's.
    response = org.manager.client.patch(org.url(f"/spare-parts/{part['id']}"), headers=org.manager.headers,
                                        json={"allow_negative_stock": True})
    assert response.status_code == 403
    response = org.manager.client.post(org.url("/spare-parts"), headers=org.manager.headers,
                                       json={"part_number": "NEG-1", "name": "x", "allow_negative_stock": True})
    assert response.status_code == 403
    assert org.admin.client.patch(org.url(f"/spare-parts/{part['id']}"), headers=org.admin.headers,
                                  json={"allow_negative_stock": True}).json()["allow_negative_stock"] is True


def test_negative_stock_when_allowed(org):
    part = create_part(org, opening_quantity=1)
    url = org.url(f"/spare-parts/{part['id']}")
    org.admin.client.patch(url, headers=org.admin.headers, json={"allow_negative_stock": True})
    assert move(org, part["id"], transaction_type="adjustment", quantity=-3, note="Avance").json()["balance_after"] == -2
    response = org.admin.client.patch(url, headers=org.admin.headers, json={"allow_negative_stock": False})
    assert response.status_code == 409 and response.json()["code"] == "negative_stock_present"


def test_parts_used_on_interventions(org, superuser_engine):
    part = create_part(org, opening_quantity=5, unit_cost="20.00", minimum_stock=2)
    equipment, wo, intervention = working_intervention(org)
    used = use(org, wo, intervention, part["id"], 3)
    assert used.status_code == 201, used.text
    assert used.json()["unit_cost_snapshot"] == "20.00" and used.json()["total_cost"] == "60.00"
    stock = org.viewer.client.get(org.url(f"/spare-parts/{part['id']}"), headers=org.viewer.headers).json()
    assert stock["quantity_on_hand"] == 2 and stock["is_low_stock"] is True
    ledger = org.viewer.client.get(org.url(f"/spare-parts/{part['id']}/transactions"),
                                   headers=org.viewer.headers).json()["items"]
    assert ledger[0]["transaction_type"] == "consumption" and ledger[0]["work_order_id"] == wo["id"]
    assert ledger[0]["quantity_change"] == -3 and ledger[0]["intervention_part_id"] == used.json()["id"]
    with superuser_engine.connect() as conn:
        alerts = conn.execute(text("SELECT membership_id FROM notifications WHERE type = 'low_stock' "
                                   "AND entity_id = :p"), {"p": part["id"]}).scalars().all()
    assert {str(m) for m in alerts} == {org.manager.membership_id, org.admin.membership_id}

    # The cost is a snapshot: a later price change does not alter it.
    org.manager.client.patch(org.url(f"/spare-parts/{part['id']}"), headers=org.manager.headers,
                             json={"unit_cost": "99.00"})
    parts_url = org.url(f"/work-orders/{wo['id']}/interventions/{intervention['id']}/parts")
    assert org.viewer.client.get(parts_url, headers=org.viewer.headers).json()[0]["unit_cost_snapshot"] == "20.00"
    ivs = org.viewer.client.get(org.url(f"/work-orders/{wo['id']}/interventions"), headers=org.viewer.headers).json()
    assert ivs[0]["parts_cost"] == "60.00"
    history = org.viewer.client.get(org.url(f"/equipment/{equipment['id']}/history"),
                                    headers=org.viewer.headers).json()
    assert history["totals"]["parts_cost"] == "60.00"

    over = use(org, wo, intervention, part["id"], 3)
    assert over.status_code == 409 and over.json()["code"] == "insufficient_stock"
    # A return from the work order puts stock back (managers with inventory.transact).
    returned = move(org, part["id"], transaction_type="return", quantity=1, work_order_id=wo["id"])
    assert returned.status_code == 201 and returned.json()["balance_after"] == 3


def test_part_use_rules(org):
    part = create_part(org, opening_quantity=5)
    _equipment, wo, intervention = working_intervention(org)
    tech2 = org.join(org.roles["technician"], "tech2")
    assert use(org, wo, intervention, part["id"], 1, actor=tech2).status_code == 403  # not assigned
    assert use(org, wo, intervention, part["id"], 1, actor=org.viewer).status_code == 403
    assert use(org, wo, intervention, part["id"], 0).status_code == 422
    org.manager.client.post(org.url(f"/spare-parts/{part['id']}/archive"), headers=org.manager.headers)
    response = use(org, wo, intervention, part["id"], 1)
    assert response.status_code == 409 and response.json()["code"] == "spare_part_archived"
    org.manager.client.post(org.url(f"/spare-parts/{part['id']}/restore"), headers=org.manager.headers)
    org.technician.client.post(org.url(f"/work-orders/{wo['id']}/status"), headers=org.technician.headers,
                               json={"status": "completed", "completion_summary": "OK"})
    response = use(org, wo, intervention, part["id"], 1)
    assert response.status_code == 409 and response.json()["code"] == "work_order_closed"


def test_concurrent_consumption_never_overdraws(org, sf):
    """Two transactions racing for the last units: the row lock serialises them."""
    import threading

    from app.db.tenant import tenant_session
    from app.schemas.inventory import TransactionCreate
    from app.services import inventory_service
    from app.services.inventory_service import InsufficientStock

    part = create_part(org, opening_quantity=3)
    results = []

    def take():
        try:
            with tenant_session(org.manager.user_id, org.company_id, session_factory=sf) as db:
                from app.db.tenant import current_tenant

                inventory_service.record_transaction(db, current_tenant(db), part["id"], TransactionCreate(
                    transaction_type="adjustment", quantity=-2, note="race"), None)
            results.append("ok")
        except InsufficientStock:
            results.append("refused")

    threads = [threading.Thread(target=take) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert sorted(results) == ["ok", "refused"]
    final = org.manager.client.get(org.url(f"/spare-parts/{part['id']}"), headers=org.manager.headers).json()
    assert final["quantity_on_hand"] == 1


def test_list_and_archive(org):
    low = create_part(org, part_number="FLT-01", name="Filtre à huile", opening_quantity=1, minimum_stock=2)
    ok = create_part(org, part_number="CRT-02", name="Courroie", opening_quantity=9, minimum_stock=2)
    url = org.url("/spare-parts")

    def ids(**params):
        return [p["id"] for p in org.viewer.client.get(url, headers=org.viewer.headers, params=params).json()["items"]]

    assert ids() == [ok["id"], low["id"]]  # by part number
    assert ids(low_stock=True) == [low["id"]]
    assert ids(search="huile") == [low["id"]]
    archived = org.manager.client.post(org.url(f"/spare-parts/{ok['id']}/archive"), headers=org.manager.headers)
    assert archived.json()["archived_at"]
    assert ids() == [low["id"]] and len(ids(include_archived=True)) == 2
    response = move(org, ok["id"], transaction_type="receipt", quantity=1)
    assert response.status_code == 409 and response.json()["code"] == "spare_part_archived"
    response = org.manager.client.patch(org.url(f"/spare-parts/{ok['id']}"), headers=org.manager.headers,
                                        json={"name": "x"})
    assert response.status_code == 409


def test_tenant_isolation(org, other_org):
    theirs = create_part(other_org, opening_quantity=5)
    assert org.manager.client.get(org.url(f"/spare-parts/{theirs['id']}"), headers=org.manager.headers).status_code == 404
    assert move(org, theirs["id"], transaction_type="receipt", quantity=1).status_code == 404
    _equipment, wo, intervention = working_intervention(org)
    response = use(org, wo, intervention, theirs["id"], 1)
    assert response.status_code == 404 and response.json()["code"] == "spare_part_not_found"
    mine = create_part(org, opening_quantity=5)
    response = move(org, mine["id"], transaction_type="return", quantity=1,
                    work_order_id=other_org.manager.client.post(
                        other_org.url("/work-orders"), headers=other_org.manager.headers,
                        json={"equipment_id": make_equipment(other_org)["id"], "title": "x"}).json()["id"])
    assert response.status_code == 404
    theirs_after = other_org.manager.client.get(other_org.url(f"/spare-parts/{theirs['id']}"),
                                                headers=other_org.manager.headers).json()
    assert theirs_after["quantity_on_hand"] == 5


@pytest.mark.parametrize("bad", ["", "-leading", "a;b", "a" * 101])
def test_part_number_validation(org, bad):
    response = org.manager.client.post(org.url("/spare-parts"), headers=org.manager.headers,
                                       json={"part_number": bad, "name": "x"})
    assert response.status_code == 422
