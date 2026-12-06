"""Registration, login, tokens, cookies, refresh rotation and revocation."""

from __future__ import annotations

import threading
import time
import jwt
import pytest

from app.core import security
from app.core.config import get_settings
from app.core.security import hash_refresh_token
from app.db.tenant import user_session
from app.repositories import users
from app.services import auth_service
from app.services.auth_service import RefreshConflict
from app.core.errors import InvalidSession
from tests.api.conftest import (
    API,
    PASSWORD,
    bearer,
    csrf_headers,
    email_for,
    login,
    refresh,
    register,
    set_refresh_cookie,
    signed_up,
)

# ------------------------------------------------------------------------ registration


def test_register_returns_user_without_secrets(client):
    email = email_for()
    response = register(client, email, preferred_language="ar")
    assert response.status_code == 201
    body = response.json()
    assert body["email"] == email and body["preferred_language"] == "ar"
    assert "password" not in response.text and "argon2" not in response.text
    assert not response.cookies  # registration does not sign in


def test_register_duplicate_email_is_409_case_insensitive(client):
    email = email_for()
    assert register(client, email).status_code == 201
    response = register(client, email.upper())
    assert response.status_code == 409
    assert response.json()["code"] == "email_unavailable"


@pytest.mark.parametrize(
    ("payload", "field"),
    [
        ({"password": "short"}, "password"),
        ({"password": " leading-space-password"}, "password"),
        ({"email": "not-an-email"}, "email"),
        ({"full_name": ""}, "full_name"),
        ({"preferred_language": "de"}, "preferred_language"),
        ({"is_platform_admin": True}, "is_platform_admin"),  # extra fields are rejected
    ],
)
def test_register_validation(client, payload, field):
    body = {"email": email_for(), "password": PASSWORD, "full_name": "X", **payload}
    response = client.post(f"{API}/auth/register", json=body)
    assert response.status_code == 422
    problem = response.json()
    assert problem["code"] == "validation_error"
    assert any(field in err["loc"] for err in problem["errors"])
    assert PASSWORD not in response.text


def test_password_equal_to_email_rejected(client):
    email = email_for()
    response = register(client, email, password=email)
    assert response.status_code == 422


# ------------------------------------------------------------------------ login


def test_login_issues_access_token_and_cookies(client):
    email = email_for()
    register(client, email)
    response = login(client, email)
    assert response.status_code == 200
    body = response.json()
    s = get_settings()
    assert body["token_type"] == "bearer" and body["expires_in"] == s.access_token_ttl_seconds
    assert body["user"]["email"] == email

    # The refresh token never appears in the body.
    raw_refresh = client.cookies.get(s.refresh_cookie_name)
    assert raw_refresh and raw_refresh not in response.text
    assert body["csrf_token"] == client.cookies.get(s.csrf_cookie_name)

    set_cookies = response.headers.get_list("set-cookie")
    refresh_cookie = next(c for c in set_cookies if c.startswith(s.refresh_cookie_name + "="))
    csrf_cookie = next(c for c in set_cookies if c.startswith(s.csrf_cookie_name + "="))
    lowered = refresh_cookie.lower()
    assert "httponly" in lowered and "secure" in lowered and "samesite=strict" in lowered
    assert f"path={s.auth_path}".lower() in lowered
    assert s.refresh_cookie_name.startswith("__Secure-")
    assert "httponly" not in csrf_cookie.lower() and "path=/;" in csrf_cookie.lower() + ";"
    assert s.csrf_cookie_name.startswith("__Host-")

    claims = jwt.decode(body["access_token"], options={"verify_signature": False})
    assert claims["typ"] == "access" and claims["sub"] == body["user"]["id"]
    assert set(claims) >= {"iss", "aud", "sub", "sid", "jti", "iat", "nbf", "exp"}


def test_login_errors_are_generic(client):
    email = email_for()
    register(client, email)
    wrong_password = login(client, email, "wrong-password-123")
    unknown_user = login(client, email_for("nobody"), PASSWORD)
    assert wrong_password.status_code == unknown_user.status_code == 401
    assert wrong_password.json() == unknown_user.json()
    assert wrong_password.json()["code"] == "invalid_credentials"
    assert "set-cookie" not in wrong_password.headers


def test_inactive_user_gets_the_same_generic_error(client, superuser_engine):
    from sqlalchemy import text

    email = email_for()
    register(client, email)
    with superuser_engine.begin() as conn:  # staging: deactivation is a future admin feature
        conn.execute(text("UPDATE users SET is_active = false WHERE lower(email) = lower(:e)"), {"e": email})
    response = login(client, email)
    assert response.status_code == 401 and response.json()["code"] == "invalid_credentials"


def test_login_email_is_case_insensitive(client):
    email = email_for()
    register(client, email)
    assert login(client, email.upper()).status_code == 200


def test_login_rehashes_outdated_password_hash(client, settings, monkeypatch):
    email = email_for()
    register(client, email)  # hashed with the cheap test parameters
    monkeypatch.setattr(settings, "argon2_time_cost", 2)
    security._hasher.cache_clear()
    response = login(client, email)
    assert response.status_code == 200
    user_id = response.json()["user"]["id"]
    with user_session(user_id) as db:
        stored = users.get_password_hash(db, user_id)
    assert "t=2" in stored and not security.password_needs_rehash(stored)
    assert security.verify_password(PASSWORD, stored)


def test_me_requires_a_token(client):
    response = client.get(f"{API}/me")
    assert response.status_code == 401
    assert response.json()["code"] == "not_authenticated"
    assert response.headers["www-authenticate"].startswith("Bearer")


def test_me_returns_the_token_owner(account):
    response = account.client.get(f"{API}/me", headers=account.headers)
    assert response.status_code == 200
    assert response.json()["id"] == str(account.user_id)


# ------------------------------------------------------------------------ JWT tampering


def _forge(claims_override: dict, *, key: str | None = None, algorithm: str = "HS256",
           drop: tuple[str, ...] = ()) -> callable:
    def build(account) -> str:
        real = jwt.decode(account.access_token, options={"verify_signature": False})
        claims = {**real, **claims_override}
        for name in drop:
            claims.pop(name, None)
        secret = key if key is not None else get_settings().jwt_secret.get_secret_value()
        return jwt.encode(claims, secret, algorithm=algorithm)

    return build


@pytest.mark.parametrize(
    "forge",
    [
        pytest.param(_forge({}, key="another-secret-another-secret-123456"), id="wrong-key"),
        pytest.param(_forge({"exp": int(time.time()) - 60}), id="expired"),
        pytest.param(_forge({"aud": "someone-else"}), id="wrong-audience"),
        pytest.param(_forge({"iss": "someone-else"}), id="wrong-issuer"),
        pytest.param(_forge({"typ": "refresh"}), id="wrong-type"),
        pytest.param(_forge({}, drop=("sid",)), id="missing-session"),
        pytest.param(_forge({"sub": "not-a-uuid"}), id="bad-subject"),
        pytest.param(_forge({"nbf": int(time.time()) + 3600}), id="not-yet-valid"),
        pytest.param(lambda a: a.access_token[:-4] + "AAAA", id="bad-signature"),
        pytest.param(lambda a: "garbage", id="garbage"),
        pytest.param(
            lambda a: jwt.encode(jwt.decode(a.access_token, options={"verify_signature": False}),
                                 key="", algorithm="none"),
            id="alg-none",
        ),
    ],
)
def test_tampered_tokens_are_rejected(account, forge):
    response = account.client.get(f"{API}/me", headers=bearer(forge(account)))
    assert response.status_code == 401
    assert response.json()["code"] == "invalid_session"


def test_token_for_another_user_with_foreign_session_is_rejected(make_client):
    """A correctly signed token whose sid belongs to a different user is useless."""
    a, b = signed_up(make_client()), signed_up(make_client())
    claims_b = jwt.decode(b.access_token, options={"verify_signature": False})
    token = _forge({"sid": claims_b["sid"]})(a)
    assert a.client.get(f"{API}/me", headers=bearer(token)).status_code == 401


# ------------------------------------------------------------------------ refresh


def test_refresh_rotates_token_and_cookie(account):
    s = get_settings()
    client = account.client
    old_cookie = client.cookies.get(s.refresh_cookie_name)
    response = refresh(client)
    assert response.status_code == 200, response.text
    body = response.json()
    new_cookie = client.cookies.get(s.refresh_cookie_name)
    assert new_cookie and new_cookie != old_cookie
    assert body["csrf_token"] == client.cookies.get(s.csrf_cookie_name)
    assert new_cookie not in response.text
    assert client.get(f"{API}/me", headers=bearer(body["access_token"])).status_code == 200
    # The same session continues.
    old_sid = jwt.decode(account.access_token, options={"verify_signature": False})["sid"]
    new_sid = jwt.decode(body["access_token"], options={"verify_signature": False})["sid"]
    assert old_sid == new_sid


def test_refresh_without_cookie_is_401(client):
    response = client.post(f"{API}/auth/refresh", headers={"X-CSRF-Token": "x"})
    assert response.status_code == 401 and response.json()["code"] == "invalid_session"


def test_refresh_with_unknown_cookie_is_401_and_clears_cookies(client):
    s = get_settings()
    forged = "forged-token"
    set_refresh_cookie(client, forged)
    response = client.post(f"{API}/auth/refresh",
                           headers={"X-CSRF-Token": security.csrf_token_for(hash_refresh_token(forged))})
    assert response.status_code == 401 and response.json()["code"] == "invalid_session"
    assert any(c.startswith(s.refresh_cookie_name) and "max-age=0" in c.lower()
               for c in response.headers.get_list("set-cookie"))


def test_reuse_within_grace_is_409_and_keeps_the_session(account):
    s = get_settings()
    client = account.client
    old_cookie = client.cookies.get(s.refresh_cookie_name)
    old_csrf = csrf_headers(client)
    assert refresh(client).status_code == 200
    newest_cookie = client.cookies.get(s.refresh_cookie_name)

    # A second tab still holding the previous cookie.
    set_refresh_cookie(client, old_cookie)
    response = refresh(client, headers=old_csrf)
    assert response.status_code == 409
    assert response.json()["code"] == "refresh_conflict"

    # The latest token still works: the session was not revoked.
    set_refresh_cookie(client, newest_cookie)
    assert refresh(client, headers={"X-CSRF-Token": security.csrf_token_for(
        hash_refresh_token(newest_cookie))}).status_code == 200


def test_reuse_after_grace_revokes_the_whole_session(account, settings, monkeypatch):
    monkeypatch.setattr(settings, "refresh_reuse_grace_seconds", 1)
    s = get_settings()
    client = account.client
    stolen = client.cookies.get(s.refresh_cookie_name)
    stolen_csrf = csrf_headers(client)
    rotated = refresh(client)
    assert rotated.status_code == 200
    legit_cookie = client.cookies.get(s.refresh_cookie_name)
    legit_access = rotated.json()["access_token"]

    time.sleep(1.3)
    set_refresh_cookie(client, stolen)
    replay = refresh(client, headers=stolen_csrf)
    assert replay.status_code == 401
    assert replay.json()["code"] == "invalid_session"

    # Every token of the session is dead, including the legitimate latest ones.
    set_refresh_cookie(client, legit_cookie)
    legit_csrf = {"X-CSRF-Token": security.csrf_token_for(hash_refresh_token(legit_cookie))}
    assert refresh(client, headers=legit_csrf).status_code == 401
    assert client.get(f"{API}/me", headers=bearer(legit_access)).status_code == 401


def test_concurrent_refresh_one_wins_one_conflicts(account):
    """Two requests racing with the same refresh token: row locks serialize them; exactly
    one rotation happens and the loser gets 409 (not a revocation)."""
    raw = account.client.cookies.get(get_settings().refresh_cookie_name)
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def worker() -> None:
        barrier.wait()
        try:
            auth_service.refresh(refresh_token=raw)
            outcomes.append("rotated")
        except RefreshConflict:
            outcomes.append("conflict")
        except InvalidSession:
            outcomes.append("invalid")

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert sorted(outcomes) == ["conflict", "rotated"]
    assert account.client.get(f"{API}/me", headers=account.headers).status_code == 200


def test_concurrent_refresh_over_http(make_client, account):
    s = get_settings()
    raw = account.client.cookies.get(s.refresh_cookie_name)
    csrf = csrf_headers(account.client)
    clients = [make_client(), make_client()]
    for c in clients:
        set_refresh_cookie(c, raw)
    barrier = threading.Barrier(2)
    statuses: list[int] = []

    def worker(c) -> None:
        barrier.wait()
        statuses.append(c.post(f"{API}/auth/refresh", headers=csrf).status_code)

    threads = [threading.Thread(target=worker, args=(c,)) for c in clients]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert sorted(statuses) == [200, 409]


def test_expired_refresh_token_is_rejected(account, settings, monkeypatch):
    s = get_settings()
    raw = account.client.cookies.get(s.refresh_cookie_name)
    # Rotate into a token that expires almost immediately (the service computes expiry
    # from settings; the DB caps it at the session's absolute expiry).
    monkeypatch.setattr(settings, "refresh_idle_ttl_seconds", 1)
    issued = auth_service.refresh(refresh_token=raw)
    time.sleep(1.3)
    with pytest.raises(InvalidSession):
        auth_service.refresh(refresh_token=issued.refresh_token)


# ------------------------------------------------------------------------ revocation


def test_logout_revokes_immediately(account):
    client = account.client
    response = client.post(f"{API}/auth/logout", headers={**csrf_headers(client), **account.headers})
    assert response.status_code == 204
    s = get_settings()
    assert any(c.startswith(s.refresh_cookie_name + '=""') or "max-age=0" in c.lower()
               for c in response.headers.get_list("set-cookie"))
    # The (not yet expired) access token stops working at once.
    assert client.get(f"{API}/me", headers=account.headers).status_code == 401


def test_logout_with_cookie_only_revokes_the_session(account):
    client = account.client
    raw = client.cookies.get(get_settings().refresh_cookie_name)
    csrf = csrf_headers(client)
    assert client.post(f"{API}/auth/logout", headers=csrf).status_code == 204
    assert client.get(f"{API}/me", headers=account.headers).status_code == 401
    with pytest.raises(InvalidSession):
        auth_service.refresh(refresh_token=raw)


def test_logout_is_idempotent_without_credentials(client):
    assert client.post(f"{API}/auth/logout").status_code == 204


def test_logout_all_revokes_every_session(make_client):
    first = signed_up(make_client())
    second_client = make_client()
    second = login(second_client, first.email).json()["access_token"]
    response = first.client.post(f"{API}/auth/logout-all", headers=first.headers)
    assert response.status_code == 204
    assert first.client.get(f"{API}/me", headers=first.headers).status_code == 401
    assert second_client.get(f"{API}/me", headers=bearer(second)).status_code == 401
    assert refresh(second_client).status_code == 401


def test_password_change_revokes_other_sessions_only(make_client):
    me = signed_up(make_client())
    other_client = make_client()
    other_token = login(other_client, me.email).json()["access_token"]
    new_password = "a-brand-new-passphrase"
    response = me.client.post(f"{API}/me/password", headers=me.headers,
                              json={"current_password": PASSWORD, "new_password": new_password})
    assert response.status_code == 204
    assert me.client.get(f"{API}/me", headers=me.headers).status_code == 200
    assert other_client.get(f"{API}/me", headers=bearer(other_token)).status_code == 401
    assert refresh(other_client).status_code == 401
    probe = make_client()
    assert login(probe, me.email).status_code == 401
    assert login(probe, me.email, new_password).status_code == 200


def test_password_change_rejects_wrong_current_password(account):
    response = account.client.post(
        f"{API}/me/password", headers=account.headers,
        json={"current_password": "not-my-password", "new_password": "another-long-password"},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "invalid_current_password"


def test_password_change_rejects_same_password(account):
    response = account.client.post(f"{API}/me/password", headers=account.headers,
                                    json={"current_password": PASSWORD, "new_password": PASSWORD})
    assert response.status_code == 422
    assert response.json()["code"] == "password_unchanged"


def test_password_change_with_revoked_session_is_401(account):
    account.client.post(f"{API}/auth/logout", headers={**csrf_headers(account.client), **account.headers})
    response = account.client.post(
        f"{API}/me/password", headers=account.headers,
        json={"current_password": PASSWORD, "new_password": "another-long-password"},
    )
    assert response.status_code == 401


def test_sessions_expire_absolutely(account, superuser_engine):
    """Staging an elapsed absolute lifetime: access and refresh both stop working."""
    from sqlalchemy import text

    sid = jwt.decode(account.access_token, options={"verify_signature": False})["sid"]
    with superuser_engine.begin() as conn:
        conn.execute(text("UPDATE auth_sessions SET created_at = now() - interval '2 days', "
                          "expires_at = now() - interval '1 second' WHERE id = :sid"), {"sid": sid})
    assert account.client.get(f"{API}/me", headers=account.headers).status_code == 401
    assert refresh(account.client).status_code == 401


def test_auth_sessions_are_private_to_their_user(make_client):
    """RLS: a user session sees only its own login sessions; refresh tokens and throttle
    counters are not readable by the application role at all."""
    from sqlalchemy import text

    a, b = signed_up(make_client()), signed_up(make_client())
    with user_session(a.user_id) as db:
        owners = set(db.execute(text("SELECT user_id FROM auth_sessions")).scalars())
        assert owners == {a.user_id}
    with user_session(b.user_id) as db:
        from tests.factories import raises_pg
        import psycopg.errors as pg

        with raises_pg(pg.InsufficientPrivilege):
            db.execute(text("SELECT token_hash FROM refresh_tokens LIMIT 1"))
