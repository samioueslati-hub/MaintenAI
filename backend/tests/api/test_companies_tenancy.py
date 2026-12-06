"""Company creation, the company picker and verified tenant context over HTTP."""

from __future__ import annotations

import uuid

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.api.deps import TenantDb, require_permission
from app.db.tenant import TenantContext
from tests.api.conftest import API, BASE_URL, csrf_headers, signed_up
from tests.factories import Member, accept, invite


def _slug() -> str:
    return f"co-{uuid.uuid4().hex[:10]}"


def _create_company(account, slug: str | None = None):
    return account.client.post(f"{API}/companies", headers=account.headers,
                               json={"name": "Usine Test", "slug": slug or _slug()})


@pytest.fixture
def owner(make_client):
    account = signed_up(make_client(), "owner")
    company = _create_company(account).json()
    account.company_id = company["id"]
    return account


def _member(owner, account, role_key: str) -> None:
    picker = owner.client.get(f"{API}/me/companies", headers=owner.headers).json()
    admin = Member(owner.user_id, uuid.UUID(owner.company_id),
                   uuid.UUID(picker[0]["membership_id"]), owner.email)
    accept(account.user_id, invite(admin, account.email, role_key))


def test_create_company_makes_caller_admin(owner):
    context = owner.client.get(f"{API}/companies/{owner.company_id}/context", headers=owner.headers)
    assert context.status_code == 200
    body = context.json()
    assert body["role"]["template_key"] == "company_admin"
    assert "company.manage" in body["permissions"]
    assert body["permissions"] == sorted(body["permissions"])


def test_company_picker_lists_memberships(owner):
    picker = owner.client.get(f"{API}/me/companies", headers=owner.headers)
    assert picker.status_code == 200
    assert [m["company"]["id"] for m in picker.json()] == [owner.company_id]


def test_duplicate_slug_is_409(owner, make_client):
    other = signed_up(make_client())
    slug = _slug()
    assert _create_company(other, slug).status_code == 201
    response = _create_company(owner, slug)
    assert response.status_code == 409 and response.json()["code"] == "already_exists"


@pytest.mark.parametrize(
    ("payload", "status"),
    [({"name": "X", "slug": "Bad Slug"}, 422), ({"name": "X", "slug": "ok-slug", "timezone": "Mars/Base"}, 422),
     ({"name": "X", "slug": "ok-slug", "company_id": str(uuid.uuid4())}, 422)],
)
def test_company_validation(owner, payload, status):
    if "slug" in payload and payload["slug"] == "ok-slug":
        payload = {**payload, "slug": _slug()}
    response = owner.client.post(f"{API}/companies", headers=owner.headers, json=payload)
    assert response.status_code == status


def test_non_member_cannot_read_company_context(owner, make_client):
    outsider = signed_up(make_client(), "outsider")
    response = outsider.client.get(f"{API}/companies/{owner.company_id}/context", headers=outsider.headers)
    assert response.status_code == 403
    assert response.json()["code"] == "company_access_denied"


def test_unknown_company_is_indistinguishable_from_foreign(owner):
    response = owner.client.get(f"{API}/companies/{uuid.uuid4()}/context", headers=owner.headers)
    assert response.status_code == 403
    assert response.json()["code"] == "company_access_denied"


def test_malformed_company_id_is_422(owner):
    response = owner.client.get(f"{API}/companies/not-a-uuid/context", headers=owner.headers)
    assert response.status_code == 422


def test_revoked_session_is_401_before_company_check(owner):
    owner.client.post(f"{API}/auth/logout", headers={**csrf_headers(owner.client), **owner.headers})
    response = owner.client.get(f"{API}/companies/{owner.company_id}/context", headers=owner.headers)
    assert response.status_code == 401


def test_member_role_is_reflected_in_context(owner, make_client):
    viewer = signed_up(make_client(), "viewer")
    _member(owner, viewer, "viewer")
    body = viewer.client.get(f"{API}/companies/{owner.company_id}/context", headers=viewer.headers).json()
    assert body["role"]["template_key"] == "viewer"
    assert "company.manage" not in body["permissions"]


def test_disabled_membership_loses_access(owner, make_client, superuser_engine):
    from sqlalchemy import text

    tech = signed_up(make_client(), "tech")
    _member(owner, tech, "technician")
    url = f"{API}/companies/{owner.company_id}/context"
    assert tech.client.get(url, headers=tech.headers).status_code == 200
    with superuser_engine.begin() as conn:  # staging: member management is Phase 2.2
        conn.execute(text("UPDATE company_memberships SET status = 'disabled', disabled_at = now() "
                          "WHERE user_id = :u"), {"u": tech.user_id})
    assert tech.client.get(url, headers=tech.headers).status_code == 403


def test_require_permission_dependency(owner, make_client, api_app):
    """require_permission() is the building block for Phase 2.2+ routes."""
    probe = FastAPI()
    from app.core.errors import install_error_handlers

    install_error_handlers(probe)

    @probe.get("/companies/{company_id}/manage")
    def manage(db: TenantDb, ctx: TenantContext = Depends(require_permission("company.manage"))):
        return {"role": ctx.role_name}

    viewer = signed_up(make_client(), "viewer")
    _member(owner, viewer, "viewer")
    with TestClient(probe, base_url=BASE_URL) as c:
        allowed = c.get(f"/companies/{owner.company_id}/manage", headers=owner.headers)
        denied = c.get(f"/companies/{owner.company_id}/manage", headers=viewer.headers)
    assert allowed.status_code == 200
    assert denied.status_code == 403
    assert denied.json()["code"] == "permission_denied"
