"""Employee invitations: issue, deliver, accept, revoke - and every way acceptance fails."""

from __future__ import annotations

import hashlib
import logging
import uuid

import psycopg.errors as pg
import pytest
from sqlalchemy import text

from app.core.mailer import InvitationMessage, LoggingMailer, get_mailer
from app.db.tenant import tenant_session
from tests.api.conftest import API, email_for, signed_up
from tests.factories import raises_pg


def _invite(org, actor, email, role_key="technician", **extra):
    return actor.client.post(org.url("/invitations"), headers=actor.headers,
                             json={"email": email, "role_id": org.roles[role_key], **extra})


def _accept(account, token):
    return account.client.post(f"{API}/invitations/accept", headers=account.headers, json={"token": token})


def test_full_invitation_lifecycle(org, make_client, superuser_engine):
    invitee = signed_up(make_client(), "invitee")
    created = _invite(org, org.admin, invitee.email)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "pending" and body["role"]["template_key"] == "technician"
    assert body["invited_by_membership_id"] == org.admin.membership_id
    token = body["token"]

    with superuser_engine.connect() as conn:  # only the hash is stored
        stored = conn.execute(text("SELECT token_hash FROM company_invitations WHERE id = :i"),
                              {"i": body["id"]}).scalar_one()
    assert stored == hashlib.sha256(token.encode()).hexdigest() and token not in stored

    listed = org.admin.client.get(org.url("/invitations"), headers=org.admin.headers)
    assert token not in listed.text and stored not in listed.text

    accepted = _accept(invitee, token)
    assert accepted.status_code == 200
    assert accepted.json()["company"]["id"] == org.company_id
    context = invitee.client.get(org.url("/context"), headers=invitee.headers).json()
    assert context["role"]["template_key"] == "technician"

    again = _accept(invitee, token)  # single use
    assert again.status_code == 404 and again.json()["code"] == "invitation_invalid"
    states = {i["id"]: i["status"] for i in
              org.admin.client.get(org.url("/invitations"), headers=org.admin.headers).json()["items"]}
    assert states[body["id"]] == "accepted"


def test_accept_url_uses_fragment(org, settings, monkeypatch):
    monkeypatch.setattr(settings, "frontend_url", "https://app.maintenai-test.com")
    body = _invite(org, org.admin, email_for()).json()
    assert body["accept_url"] == f"https://app.maintenai-test.com/invitations/accept#token={body['token']}"


def test_no_accept_url_without_frontend(org):
    assert _invite(org, org.admin, email_for()).json()["accept_url"] is None


@pytest.mark.parametrize("scenario", ["wrong_user", "revoked", "expired", "garbage"])
def test_acceptance_failures_are_uniform(org, make_client, superuser_engine, scenario):
    invitee = signed_up(make_client(), "invitee")
    body = _invite(org, org.admin, invitee.email).json()
    token, actor = body["token"], invitee
    if scenario == "wrong_user":
        actor = signed_up(make_client(), "someone-else")
    elif scenario == "revoked":
        org.admin.client.post(org.url(f"/invitations/{body['id']}/revoke"), headers=org.admin.headers)
    elif scenario == "expired":
        with superuser_engine.begin() as conn:
            conn.execute(text("UPDATE company_invitations SET created_at = now() - interval '9 days', "
                              "expires_at = now() - interval '1 second' WHERE id = :i"), {"i": body["id"]})
    else:
        token = "x" * 43
    response = _accept(actor, token)
    assert response.status_code == 404
    assert response.json() == {
        "type": "about:blank", "title": "Not Found", "status": 404, "code": "invitation_invalid",
        "detail": "The invitation is invalid, expired, revoked, already used or addressed to another e-mail.",
    }
    assert actor.client.get(org.url("/context"), headers=actor.headers).status_code == 403


def test_accept_requires_authentication(client):
    assert client.post(f"{API}/invitations/accept", json={"token": "x" * 43}).status_code == 401


def test_cannot_invite_existing_members(org):
    response = _invite(org, org.admin, org.viewer.email.upper())
    assert response.status_code == 409 and response.json()["code"] == "already_member"
    org.admin.client.patch(org.url(f"/members/{org.viewer.membership_id}"), headers=org.admin.headers,
                           json={"status": "disabled"})
    response = _invite(org, org.admin, org.viewer.email)
    assert response.status_code == 409 and response.json()["code"] == "member_disabled"


def test_member_of_another_company_can_be_invited(org, other_org):
    response = _invite(org, org.admin, other_org.viewer.email, "viewer")
    assert response.status_code == 201
    assert _accept(other_org.viewer, response.json()["token"]).status_code == 200
    picker = other_org.viewer.client.get(f"{API}/me/companies", headers=other_org.viewer.headers).json()
    assert {m["company"]["id"] for m in picker} == {org.company_id, other_org.company_id}


def test_duplicate_pending_invitation(org, superuser_engine):
    email = email_for()
    first = _invite(org, org.admin, email).json()
    duplicate = _invite(org, org.admin, email.upper())
    assert duplicate.status_code == 409 and duplicate.json()["code"] == "invitation_pending"
    with superuser_engine.begin() as conn:
        conn.execute(text("UPDATE company_invitations SET created_at = now() - interval '9 days', "
                          "expires_at = now() - interval '1 second' WHERE id = :i"), {"i": first["id"]})
    renewed = _invite(org, org.admin, email)
    assert renewed.status_code == 201  # the expired one is revoked automatically
    states = {i["id"]: i["status"] for i in
              org.admin.client.get(org.url("/invitations"), headers=org.admin.headers).json()["items"]}
    assert states[first["id"]] == "revoked" and states[renewed.json()["id"]] == "pending"


def test_pending_only_filter(org):
    keep = _invite(org, org.admin, email_for()).json()
    gone = _invite(org, org.admin, email_for()).json()
    org.admin.client.post(org.url(f"/invitations/{gone['id']}/revoke"), headers=org.admin.headers)
    pending = org.admin.client.get(org.url("/invitations"), headers=org.admin.headers,
                                   params={"pending_only": True}).json()
    ids = {i["id"] for i in pending["items"]}
    assert keep["id"] in ids and gone["id"] not in ids


def test_revoke(org, other_org):
    body = _invite(org, org.admin, email_for()).json()
    url = org.url(f"/invitations/{body['id']}/revoke")
    revoked = org.admin.client.post(url, headers=org.admin.headers)
    assert revoked.status_code == 200 and revoked.json()["status"] == "revoked"
    again = org.admin.client.post(url, headers=org.admin.headers)
    assert again.status_code == 409 and again.json()["code"] == "invitation_not_pending"
    foreign = other_org.admin.client.post(other_org.url(f"/invitations/{body['id']}/revoke"),
                                          headers=other_org.admin.headers)
    assert foreign.status_code == 404 and foreign.json()["code"] == "invitation_not_found"
    missing = org.admin.client.post(org.url(f"/invitations/{uuid.uuid4()}/revoke"), headers=org.admin.headers)
    assert missing.status_code == 404


@pytest.mark.parametrize("who", ["manager", "technician", "viewer"])
def test_only_user_manage_can_invite_or_list(org, who):
    actor = getattr(org, who)
    assert _invite(org, actor, email_for()).status_code == 403
    assert actor.client.get(org.url("/invitations"), headers=actor.headers).status_code == 403


def test_delegated_inviter_cannot_invite_above_own_permissions(org):
    limited = org.admin.client.post(org.url("/roles"), headers=org.admin.headers, json={
        "name": "Recruiter", "permissions": ["user.view", "user.manage"]}).json()
    recruiter = org.join(limited["id"], "recruiter")
    response = _invite(org, recruiter, email_for(), "company_admin")
    assert response.status_code == 403 and response.json()["code"] == "privilege_escalation"
    admin_invite = _invite(org, org.admin, email_for(), "company_admin").json()
    revoke = recruiter.client.post(org.url(f"/invitations/{admin_invite['id']}/revoke"),
                                   headers=recruiter.headers)
    assert revoke.status_code == 403


@pytest.mark.parametrize(
    "payload",
    [{"email": "not-an-email"}, {"expires_in_days": 0}, {"expires_in_days": 31}, {"company_id": "x"}],
)
def test_invitation_validation(org, payload):
    body = {"email": email_for(), "role_id": org.roles["viewer"], **payload}
    assert org.admin.client.post(org.url("/invitations"), headers=org.admin.headers, json=body).status_code == 422


def test_unknown_role_in_invitation(org, other_org):
    response = org.admin.client.post(org.url("/invitations"), headers=org.admin.headers,
                                     json={"email": email_for(), "role_id": other_org.roles["viewer"]})
    assert response.status_code == 422 and response.json()["code"] == "unknown_role"


# ------------------------------------------------------------------------ delivery


class RecordingMailer:
    def __init__(self) -> None:
        self.sent: list[InvitationMessage] = []

    def send_invitation(self, message: InvitationMessage) -> None:
        self.sent.append(message)


def test_mailer_receives_the_invitation_after_commit(org, api_app):
    mailer = RecordingMailer()
    api_app.dependency_overrides[get_mailer] = lambda: mailer
    try:
        email = email_for()
        body = _invite(org, org.admin, email, "viewer").json()
    finally:
        api_app.dependency_overrides.pop(get_mailer)
    assert len(mailer.sent) == 1
    message = mailer.sent[0]
    assert (message.to, message.token, message.role_name, message.company_name) == (
        email, body["token"], "Viewer", "Usine Test")


def test_mailer_not_called_when_invitation_fails(org, api_app):
    mailer = RecordingMailer()
    api_app.dependency_overrides[get_mailer] = lambda: mailer
    try:
        assert _invite(org, org.admin, org.viewer.email).status_code == 409
    finally:
        api_app.dependency_overrides.pop(get_mailer)
    assert mailer.sent == []


def test_logging_mailer_never_logs_the_token(caplog):
    caplog.set_level(logging.DEBUG, logger="maintenai.mailer")
    from datetime import UTC, datetime

    LoggingMailer().send_invitation(InvitationMessage(
        to="a@maintenai-test.com", company_name="C", role_name="Viewer",
        accept_url="https://app/invitations/accept#token=SECRET-TOKEN", token="SECRET-TOKEN",
        expires_at=datetime.now(UTC)))
    assert "SECRET-TOKEN" not in caplog.text and "a@maintenai-test.com" not in caplog.text


# ------------------------------------------------------------------------ database policies (0011)


def test_members_without_user_manage_see_no_invitations_in_sql(org):
    _invite(org, org.admin, email_for())
    with tenant_session(org.technician.user_id, org.company_id) as db:
        assert db.execute(text("SELECT count(*) FROM company_invitations")).scalar_one() == 0
    with tenant_session(org.admin.user_id, org.company_id) as db:
        assert db.execute(text("SELECT count(*) FROM company_invitations")).scalar_one() >= 1


def test_members_without_user_manage_cannot_insert_invitations_in_sql(org):
    with tenant_session(org.technician.user_id, org.company_id) as db, raises_pg(pg.InsufficientPrivilege):
        db.execute(text(
            "INSERT INTO company_invitations (company_id, email, role_id, invited_by_membership_id, "
            "token_hash, expires_at) VALUES (:c, 'x@maintenai-test.com', :r, :m, repeat('a', 64), "
            "now() + interval '1 day')"),
            {"c": org.company_id, "r": org.roles["company_admin"], "m": org.technician.membership_id})


def test_inviter_cannot_be_forged_in_sql(org):
    with tenant_session(org.admin.user_id, org.company_id) as db, raises_pg(pg.InsufficientPrivilege):
        db.execute(text(
            "INSERT INTO company_invitations (company_id, email, role_id, invited_by_membership_id, "
            "token_hash, expires_at) VALUES (:c, 'y@maintenai-test.com', :r, :m, repeat('b', 64), "
            "now() + interval '1 day')"),
            {"c": org.company_id, "r": org.roles["viewer"], "m": org.viewer.membership_id})
