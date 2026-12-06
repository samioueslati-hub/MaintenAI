"""CSRF protection of the cookie-authenticated endpoints, origin checks and CORS."""

from __future__ import annotations

import pytest

from app.core.config import get_settings
from app.services import auth_service
from tests.api.conftest import ALLOWED_ORIGIN, API, csrf_headers, email_for, login, refresh, register


def _session_alive(account) -> bool:
    return account.client.get(f"{API}/me", headers=account.headers).status_code == 200


@pytest.mark.parametrize("header", [None, "", "0" * 64, "not-the-token"])
def test_refresh_requires_matching_csrf_token(account, header):
    headers = {} if header is None else {"X-CSRF-Token": header}
    response = account.client.post(f"{API}/auth/refresh", headers=headers)
    assert response.status_code == 403
    assert response.json()["code"] == "csrf_rejected"


def test_csrf_token_of_another_session_is_rejected(make_client):
    from tests.api.conftest import signed_up

    a, b = signed_up(make_client()), signed_up(make_client())
    response = a.client.post(f"{API}/auth/refresh", headers=csrf_headers(b.client))
    assert response.status_code == 403


def test_rejected_refresh_does_not_consume_the_token(account):
    account.client.post(f"{API}/auth/refresh", headers={"X-CSRF-Token": "bad"})
    assert refresh(account.client).status_code == 200


def test_logout_with_cookie_requires_csrf(account):
    response = account.client.post(f"{API}/auth/logout")  # cookie sent, no CSRF header
    assert response.status_code == 403
    assert response.json()["code"] == "csrf_rejected"
    assert _session_alive(account)


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Origin": "null"},
    ],
)
@pytest.mark.parametrize("endpoint", ["refresh", "logout"])
def test_cross_site_requests_are_rejected_even_with_token(account, headers, endpoint):
    response = account.client.post(f"{API}/auth/{endpoint}",
                                    headers={**csrf_headers(account.client), **headers})
    assert response.status_code == 403
    assert response.json()["code"] == "csrf_rejected"
    assert _session_alive(account)


def test_login_csrf_from_foreign_origin_is_rejected(client):
    email = email_for()
    register(client, email)
    response = login(client, email, headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    assert "set-cookie" not in response.headers


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": ALLOWED_ORIGIN, "Sec-Fetch-Site": "same-site"},
        {"Origin": "https://testserver", "Sec-Fetch-Site": "same-origin"},
        {},  # non-browser client
    ],
)
def test_allowed_origins_pass(account, headers):
    response = account.client.post(f"{API}/auth/refresh",
                                   headers={**csrf_headers(account.client), **headers})
    assert response.status_code == 200


def test_bearer_endpoints_do_not_rely_on_cookies(account):
    """Cookies alone never authenticate a data endpoint: no bearer token -> 401."""
    assert account.client.get(f"{API}/me").status_code == 401
    assert account.client.post(f"{API}/auth/logout-all").status_code == 401


def test_refresh_cookie_is_not_sent_outside_auth_path(account):
    request = account.client.build_request("GET", f"{API}/me")
    cookie_header = request.headers.get("cookie", "")
    assert get_settings().refresh_cookie_name not in cookie_header


# ------------------------------------------------------------------------ CORS


def test_cors_preflight_allows_configured_origin(client):
    response = client.options(
        f"{API}/auth/refresh",
        headers={"Origin": ALLOWED_ORIGIN, "Access-Control-Request-Method": "POST",
                 "Access-Control-Request-Headers": "x-csrf-token, content-type"},
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == ALLOWED_ORIGIN
    assert response.headers["access-control-allow-credentials"] == "true"
    assert "x-csrf-token" in response.headers["access-control-allow-headers"].lower()


def test_cors_preflight_rejects_other_origins(client):
    response = client.options(
        f"{API}/auth/login",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
    )
    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_cors_simple_request_from_other_origin_gets_no_cors_headers(client):
    response = client.get(f"{API}/me", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in response.headers


def test_security_headers(client):
    response = client.get(f"{API}/me")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-frame-options"] == "DENY"


def test_service_layer_has_no_csrf_bypass_for_refresh(account):
    """The CSRF check lives in the HTTP layer; the service only rotates. Documented here
    so moving the check is a conscious decision."""
    raw = account.client.cookies.get(get_settings().refresh_cookie_name)
    assert auth_service.refresh(refresh_token=raw).refresh_token != raw
