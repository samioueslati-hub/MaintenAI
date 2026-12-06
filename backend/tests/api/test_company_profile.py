"""Company profile and settings."""

from __future__ import annotations

import pytest
from sqlalchemy import text


def _audit(superuser_engine, company_id, action):
    with superuser_engine.connect() as conn:
        return conn.execute(
            text("SELECT actor_membership_id, changes, ip_address FROM audit_logs "
                 "WHERE company_id = :c AND action = :a ORDER BY created_at"),
            {"c": company_id, "a": action},
        ).all()


@pytest.mark.parametrize("who", ["admin", "manager", "technician", "viewer"])
def test_every_role_can_view_the_profile(org, who):
    account = getattr(org, who)
    response = account.client.get(org.url(), headers=account.headers)
    assert response.status_code == 200
    assert response.json()["id"] == org.company_id


def test_admin_updates_profile_and_settings(org, superuser_engine):
    response = org.admin.client.patch(org.url(), headers=org.admin.headers, json={
        "name": "Usine Sfax", "timezone": "Europe/Paris", "default_language": "ar", "country": "FR"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["name"], body["timezone"], body["default_language"], body["country"]) == (
        "Usine Sfax", "Europe/Paris", "ar", "FR")
    rows = _audit(superuser_engine, org.company_id, "company.updated")
    assert len(rows) == 1
    assert str(rows[0].actor_membership_id) == org.admin.membership_id
    assert rows[0].changes["name"] == {"from": "Usine Test", "to": "Usine Sfax"}
    assert rows[0].ip_address is not None


def test_noop_update_is_not_audited(org, superuser_engine):
    response = org.admin.client.patch(org.url(), headers=org.admin.headers, json={"name": "Usine Test"})
    assert response.status_code == 200
    assert _audit(superuser_engine, org.company_id, "company.updated") == []


@pytest.mark.parametrize("who", ["manager", "technician", "viewer"])
def test_only_company_manage_can_update(org, who):
    account = getattr(org, who)
    response = account.client.patch(org.url(), headers=account.headers, json={"name": "Hijack"})
    assert response.status_code == 403
    assert response.json()["code"] == "permission_denied"


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        ({"timezone": "Mars/Olympus"}, "invalid_value"),
        ({}, "validation_error"),
        ({"name": None}, "validation_error"),
        ({"name": "   "}, "validation_error"),
        ({"slug": "new-slug"}, "validation_error"),
        ({"status": "suspended"}, "validation_error"),
        ({"country": "tun"}, "validation_error"),
        ({"default_language": "de"}, "validation_error"),
    ],
)
def test_profile_validation(org, payload, code):
    response = org.admin.client.patch(org.url(), headers=org.admin.headers, json=payload)
    assert response.status_code == 422
    assert response.json()["code"] == code


def test_other_company_cannot_be_read_or_changed(org, other_org):
    intruder = other_org.admin
    assert intruder.client.get(org.url(), headers=intruder.headers).status_code == 403
    response = intruder.client.patch(org.url(), headers=intruder.headers, json={"name": "Hijack"})
    assert response.status_code == 403
    assert response.json()["code"] == "company_access_denied"
