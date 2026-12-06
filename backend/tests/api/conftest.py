"""API test harness: the real ASGI app over HTTPS-shaped URLs (so Secure / __Host-
cookies behave as in a browser), the real database as maintenai_app, one client IP per
client so rate limits never leak between tests. Everything created here is TEST DATA."""

from __future__ import annotations

import itertools
import uuid
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from dataclasses import dataclass

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core import client_ip as client_ip_module
from app.core import security
from app.core.config import Settings, get_settings

PASSWORD = "correct-horse-battery-staple"  # TEST DATA
BASE_URL = "https://testserver"
API = "/api/v1"
ALLOWED_ORIGIN = "https://app.maintenai-test.com"

_ips = itertools.count(1)


def new_ip() -> str:
    """Unique documentation-range (RFC 3849) address per client."""
    return f"2001:db8::{next(_ips):x}"


@pytest.fixture(scope="session")
def api_app(database) -> FastAPI:
    from app.main import create_app

    return create_app()


@pytest.fixture
def make_client(api_app) -> Iterator[Callable[..., TestClient]]:
    """New browser-like client (own cookie jar, own IP)."""
    with ExitStack() as stack:
        def factory(ip: str | None = None, **kwargs) -> TestClient:
            client = TestClient(api_app, base_url=BASE_URL, client=(ip or new_ip(), 50000), **kwargs)
            return stack.enter_context(client)

        yield factory


@pytest.fixture
def client(make_client) -> TestClient:
    return make_client()


@pytest.fixture
def settings(monkeypatch) -> Iterator[Settings]:
    """The live settings object; attribute changes are undone after the test."""
    s = get_settings()
    yield s
    monkeypatch.undo()  # restore values first, then drop caches derived from them
    client_ip_module._trusted_networks.cache_clear()
    security._hasher.cache_clear()
    security._dummy_hash.cache_clear()


def email_for(label: str = "user") -> str:
    return f"{label}-{uuid.uuid4().hex[:12]}@maintenai-test.com"


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def csrf_headers(client: TestClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get(get_settings().csrf_cookie_name) or ""}


def set_refresh_cookie(client: TestClient, raw: str) -> None:
    """Simulates a browser (tab) holding a specific refresh cookie."""
    s = get_settings()
    for cookie in list(client.cookies.jar):
        if cookie.name == s.refresh_cookie_name:
            client.cookies.jar.clear(cookie.domain, cookie.path, cookie.name)
    client.cookies.set(s.refresh_cookie_name, raw, domain="testserver.local", path=s.auth_path)


def register(client: TestClient, email: str, password: str = PASSWORD, **extra):
    return client.post(f"{API}/auth/register",
                       json={"email": email, "password": password, "full_name": "API Test", **extra})


def login(client: TestClient, email: str, password: str = PASSWORD, **kwargs):
    return client.post(f"{API}/auth/login", json={"email": email, "password": password}, **kwargs)


def refresh(client: TestClient, **kwargs):
    headers = kwargs.pop("headers", None)
    return client.post(f"{API}/auth/refresh", headers=csrf_headers(client) if headers is None else headers,
                       **kwargs)


@dataclass
class Account:
    email: str
    user_id: uuid.UUID
    access_token: str
    client: TestClient

    @property
    def headers(self) -> dict[str, str]:
        return bearer(self.access_token)


def signed_up(client: TestClient, label: str = "user") -> Account:
    email = email_for(label)
    assert register(client, email).status_code == 201
    response = login(client, email)
    assert response.status_code == 200, response.text
    body = response.json()
    return Account(email, uuid.UUID(body["user"]["id"]), body["access_token"], client)


@pytest.fixture
def account(client) -> Account:
    return signed_up(client)


# ------------------------------------------------------------------------ companies (Phase 2.2)


@dataclass
class Org:
    """A company built entirely through the API (create -> invite -> accept). TEST DATA."""

    company_id: str
    roles: dict[str, str]  # template_key -> role id
    admin: Account
    manager: Account
    technician: Account
    viewer: Account
    make_client: Callable[..., TestClient]

    def url(self, path: str = "") -> str:
        return f"{API}/companies/{self.company_id}{path}"

    def join(self, role_id: str, label: str = "member") -> Account:
        """Sign up a new user and bring them in with ``role_id`` through an invitation."""
        account = signed_up(self.make_client(), label)
        response = self.admin.client.post(self.url("/invitations"), headers=self.admin.headers,
                                          json={"email": account.email, "role_id": role_id})
        assert response.status_code == 201, response.text
        accepted = account.client.post(f"{API}/invitations/accept", headers=account.headers,
                                       json={"token": response.json()["token"]})
        assert accepted.status_code == 200, accepted.text
        account.membership_id = accepted.json()["membership_id"]
        return account


def build_org(make_client) -> Org:
    admin = signed_up(make_client(), "admin")
    created = admin.client.post(f"{API}/companies", headers=admin.headers,
                                json={"name": "Usine Test", "slug": f"org-{uuid.uuid4().hex[:12]}"})
    assert created.status_code == 201, created.text
    company_id = created.json()["id"]
    context = admin.client.get(f"{API}/companies/{company_id}/context", headers=admin.headers).json()
    admin.membership_id = context["membership_id"]
    listed = admin.client.get(f"{API}/companies/{company_id}/roles", headers=admin.headers).json()
    roles = {r["template_key"]: r["id"] for r in listed if r["template_key"]}
    org = Org(company_id, roles, admin, None, None, None, make_client)  # type: ignore[arg-type]
    org.manager = org.join(roles["maintenance_manager"], "manager")
    org.technician = org.join(roles["technician"], "technician")
    org.viewer = org.join(roles["viewer"], "viewer")
    return org


@pytest.fixture
def org(make_client) -> Org:
    return build_org(make_client)


@pytest.fixture
def other_org(make_client) -> Org:
    return build_org(make_client)


# ------------------------------------------------------------------------ equipment (Phase 2.3)


@pytest.fixture(autouse=True)
def isolated_storage(api_app, tmp_path):
    """Uploaded files go to a per-test directory, never to backend/var."""
    from app.core.storage import LocalStorage, get_storage

    storage = LocalStorage(tmp_path / "storage")
    api_app.dependency_overrides[get_storage] = lambda: storage
    yield storage
    api_app.dependency_overrides.pop(get_storage, None)


def make_equipment(org: Org, actor: Account | None = None, **fields) -> dict:
    actor = actor or org.admin
    body = {"asset_code": f"EQ-{uuid.uuid4().hex[:8]}", "name": "Presse hydraulique", **fields}
    response = actor.client.post(org.url("/equipment"), headers=actor.headers, json=body)
    assert response.status_code == 201, response.text
    return response.json()
