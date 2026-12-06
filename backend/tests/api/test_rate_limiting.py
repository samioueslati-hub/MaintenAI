"""Login / registration / password-change throttling: temporary, escalating, generic."""

from __future__ import annotations

import time

import pytest

from app.core import client_ip as client_ip_module
from tests.api.conftest import API, PASSWORD, email_for, login, new_ip, register, signed_up

WRONG = "wrong-password-0000"


@pytest.fixture
def fast_blocks(settings, monkeypatch):
    monkeypatch.setattr(settings, "throttle_base_block_seconds", 1)
    monkeypatch.setattr(settings, "throttle_max_block_seconds", 4)
    return settings


def _fail(client, email, times):
    return [login(client, email, WRONG).status_code for _ in range(times)]


def test_account_is_throttled_after_repeated_failures(make_client, settings):
    email = email_for()
    register(make_client(), email)
    attacker = make_client()
    limit = settings.login_account_max_failures
    assert _fail(attacker, email, limit) == [401] * limit
    blocked = login(attacker, email, PASSWORD)  # even the right password
    assert blocked.status_code == 429
    assert blocked.json()["code"] == "too_many_attempts"
    assert int(blocked.headers["retry-after"]) >= 1
    # The per-account block applies from any IP...
    assert login(make_client(), email, PASSWORD).status_code == 429
    # ...but other accounts on the attacker's IP are unaffected.
    other = email_for()
    register(make_client(), other)
    assert login(attacker, other, PASSWORD).status_code == 200


def test_blocked_response_does_not_reveal_whether_account_exists(make_client, settings):
    attacker = make_client()
    unknown = email_for("ghost")
    statuses = _fail(attacker, unknown, settings.login_account_max_failures + 1)
    assert statuses[-1] == 429  # unknown accounts are throttled exactly like real ones


def test_block_is_temporary_and_escalates(make_client, fast_blocks, monkeypatch):
    monkeypatch.setattr(fast_blocks, "login_account_max_failures", 2)
    email = email_for()
    register(make_client(), email)
    client = make_client()

    _fail(client, email, 2)
    first = login(client, email, WRONG)
    assert first.status_code == 429 and int(first.headers["retry-after"]) == 1
    time.sleep(1.2)
    _fail(client, email, 2)  # block level 1 -> 2 s
    second = login(client, email, WRONG)
    assert second.status_code == 429 and int(second.headers["retry-after"]) == 2
    time.sleep(2.2)
    assert login(client, email, PASSWORD).status_code == 200  # never permanent


def test_success_resets_account_counter(make_client, settings):
    email = email_for()
    register(make_client(), email)
    client = make_client()
    limit = settings.login_account_max_failures
    _fail(client, email, limit - 1)
    assert login(client, email).status_code == 200
    assert _fail(client, email, limit - 1) == [401] * (limit - 1)
    assert login(client, email).status_code == 200


def test_ip_is_throttled_across_accounts(make_client, settings, monkeypatch):
    monkeypatch.setattr(settings, "login_ip_max_failures", 3)
    ip = new_ip()
    for _ in range(3):
        login(make_client(ip), email_for("spray"), WRONG)
    victim = email_for()
    register(make_client(), victim)
    assert login(make_client(ip), victim, PASSWORD).status_code == 429
    assert login(make_client(), victim, PASSWORD).status_code == 200  # other IPs unaffected


def test_spoofed_forwarded_for_is_ignored(make_client, settings, monkeypatch):
    """Without trusted proxies, X-Forwarded-For cannot be used to dodge the IP limit."""
    monkeypatch.setattr(settings, "login_ip_max_failures", 3)
    client = make_client()
    for i in range(3):
        login(client, email_for("spray"), WRONG, headers={"X-Forwarded-For": f"198.51.100.{i}"})
    victim = email_for()
    register(make_client(), victim)
    response = login(client, victim, headers={"X-Forwarded-For": "198.51.100.200"})
    assert response.status_code == 429


def test_forwarded_for_is_honoured_from_trusted_proxy(make_client, settings, monkeypatch):
    monkeypatch.setattr(settings, "login_ip_max_failures", 2)
    monkeypatch.setattr(settings, "trusted_proxies", ["2001:db8:ffff::/48"])
    client_ip_module._trusted_networks.cache_clear()
    proxy = make_client("2001:db8:ffff::1")
    for _ in range(2):
        login(proxy, email_for("spray"), WRONG, headers={"X-Forwarded-For": "198.51.100.7"})
    victim = email_for()
    register(make_client(), victim)
    # The blocked client is 198.51.100.7, not the proxy: other users behind it still log in.
    assert login(proxy, victim, headers={"X-Forwarded-For": "198.51.100.8"}).status_code == 200
    # A client prepending a fake hop cannot escape: the right-most untrusted hop is used.
    spoofed = login(proxy, victim, headers={"X-Forwarded-For": "203.0.113.9, 198.51.100.7"})
    assert spoofed.status_code == 429


def test_registration_is_rate_limited_per_ip(make_client, settings, monkeypatch):
    monkeypatch.setattr(settings, "register_ip_max_attempts", 3)
    client = make_client()
    statuses = [register(client, email_for("bulk")).status_code for _ in range(4)]
    assert statuses == [201, 201, 201, 429]  # 3 attempts per window, then blocked
    assert register(make_client(), email_for()).status_code == 201


def test_password_change_is_rate_limited(make_client, settings):
    me = signed_up(make_client())
    body = {"current_password": WRONG, "new_password": "another-long-password"}
    statuses = [
        me.client.post(f"{API}/me/password", headers=me.headers, json=body).status_code
        for _ in range(settings.password_change_max_failures + 1)
    ]
    assert statuses[:-1] == [403] * settings.password_change_max_failures
    assert statuses[-1] == 429
    good = {"current_password": PASSWORD, "new_password": "another-long-password"}
    assert me.client.post(f"{API}/me/password", headers=me.headers, json=good).status_code == 429


def test_throttle_table_stores_no_raw_identifiers(make_client, superuser_engine):
    from sqlalchemy import text

    email = email_for("privacy")
    ip = new_ip()
    login(make_client(ip), email, WRONG)
    with superuser_engine.connect() as conn:
        keys = conn.execute(text("SELECT key_hash FROM auth_throttle")).scalars().all()
    assert keys and all(len(k) == 64 for k in keys)
    assert not any(email in k or ip in k for k in keys)
