"""No partially committed authentication state: failures roll back completely and are
reported as errors, never as successes."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api.deps import get_session_factory
from app.core.config import get_settings
from app.db.session import AUTH_INFO_KEY, get_sessionmaker
from app.db.tenant import user_session
from app.services import auth_service
from tests.api.conftest import API, BASE_URL, PASSWORD, email_for, login, new_ip, refresh, register


class CommitFailure(RuntimeError):
    pass


def _factory_failing_on_commit(predicate):
    def factory():
        session = get_sessionmaker()()
        original = session.commit

        def commit():
            if predicate(session):
                raise CommitFailure("simulated commit failure")
            original()

        session.commit = commit
        return session

    return factory


def _user_sessions_only(session) -> bool:
    return AUTH_INFO_KEY in session.info


def _app_with_factory(make_factory):
    """Separate app instance so the override never leaks into other clients."""
    from app.main import create_app

    app = create_app()
    app.dependency_overrides[get_session_factory] = make_factory
    return app


@pytest.fixture
def failing_client():
    """A client whose user-level transactions fail at COMMIT."""
    app = _app_with_factory(lambda: _factory_failing_on_commit(_user_sessions_only))
    with TestClient(app, base_url=BASE_URL, client=(new_ip(), 50000),
                    raise_server_exceptions=False) as client:
        yield client


def _session_count(user_id) -> int:
    with user_session(user_id) as db:
        return db.execute(text("SELECT count(*) FROM auth_sessions")).scalar_one()


def _user_id(email: str, client) -> str:
    return login(client, email).json()["user"]["id"]


def test_login_commit_failure_leaves_no_session_and_no_cookies(client, failing_client):
    email = email_for()
    register(client, email)
    response = login(failing_client, email)
    assert response.status_code == 500
    assert response.json()["code"] == "internal_error"
    assert "set-cookie" not in response.headers
    assert "access_token" not in response.text
    user_id = _user_id(email, client)  # a normal login afterwards
    assert _session_count(user_id) == 1  # only the normal one


def test_failed_login_creates_no_session(client):
    email = email_for()
    register(client, email)
    login(client, email, "wrong-password-0000")
    assert _session_count(_user_id(email, client)) == 1


def test_access_token_failure_rolls_back_rotation(account, monkeypatch, api_app):
    raw = account.client.cookies.get(get_settings().refresh_cookie_name)

    def broken(*args, **kwargs):
        raise RuntimeError("signing failed")

    monkeypatch.setattr(auth_service, "create_access_token", broken)
    with TestClient(api_app, base_url=BASE_URL, raise_server_exceptions=False,
                    cookies=account.client.cookies) as c:
        response = refresh(c, headers={"X-CSRF-Token": account.client.cookies.get(
            get_settings().csrf_cookie_name)})
    assert response.status_code == 500
    assert "set-cookie" not in response.headers
    monkeypatch.undo()
    # The presented token was not consumed: it still rotates normally (no false reuse).
    assert auth_service.refresh(refresh_token=raw).refresh_token != raw


def test_rotation_commit_failure_keeps_old_token_valid(account):
    raw = account.client.cookies.get(get_settings().refresh_cookie_name)
    factory = _factory_failing_on_commit(lambda s: True)
    with pytest.raises(CommitFailure):
        auth_service.refresh(refresh_token=raw, session_factory=factory)
    assert auth_service.refresh(refresh_token=raw).refresh_token != raw


def test_user_db_commit_failure_is_an_error_and_nothing_is_stored(account, failing_client):
    slug = f"tx-{email_for()[5:15]}"
    response = failing_client.post(f"{API}/companies", headers=account.headers,
                                   json={"name": "Rolled back", "slug": slug})
    assert response.status_code == 500
    companies = account.client.get(f"{API}/me/companies", headers=account.headers).json()
    assert all(c["company"]["slug"] != slug for c in companies)


def test_password_change_commit_failure_changes_nothing(make_client):
    from tests.api.conftest import signed_up

    me = signed_up(make_client())
    other = make_client()
    other_token = login(other, me.email).json()["access_token"]
    def second_user_commit():
        # change_password: user transaction #1 reads the hash, #2 writes -> fail #2.
        seen = {"n": 0}

        def predicate(session) -> bool:
            if not _user_sessions_only(session):
                return False
            seen["n"] += 1
            return seen["n"] == 2

        return _factory_failing_on_commit(predicate)

    app = _app_with_factory(second_user_commit)
    with TestClient(app, base_url=BASE_URL, raise_server_exceptions=False) as c:
        response = c.post(f"{API}/me/password", headers=me.headers,
                          json={"current_password": PASSWORD, "new_password": "new-long-password"})
    assert response.status_code == 500
    # Old password still works, other session still alive.
    assert login(make_client(), me.email).status_code == 200
    assert other.get(f"{API}/me", headers={"Authorization": f"Bearer {other_token}"}).status_code == 200


def test_throttle_failure_is_recorded_even_though_login_fails(make_client, settings, monkeypatch):
    monkeypatch.setattr(settings, "login_account_max_failures", 2)
    email = email_for()
    register(make_client(), email)
    c = make_client()
    login(c, email, "wrong-password-0000")
    login(c, email, "wrong-password-0000")
    assert login(c, email).status_code == 429
