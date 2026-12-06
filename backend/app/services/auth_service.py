"""Registration, login, refresh-token rotation, logout and password change.

Transaction strategy (see docs/api-security.md):

* Each operation runs in explicit, short transactions opened through the injected session
  factory. Nothing is visible to the client until the transaction that produced it has
  committed: cookies and tokens are built from values returned *after* commit.
* Failure counters (throttling) commit in their own transaction *before* the error is
  raised, so they survive the failed request.
* Anything that can fail after a database change (e.g. signing the access token) happens
  inside the same transaction, so a failure rolls the change back: a refresh token is
  never consumed without a new one being issued.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import psycopg.errors as pg
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError, Conflict, Forbidden, InvalidCredentials, InvalidSession
from app.core.security import (
    create_access_token,
    hash_password,
    hash_refresh_token,
    new_refresh_token,
    password_needs_rehash,
    verify_password,
)
from app.db.tenant import SessionFactory, anonymous_session, user_session
from app.models.auth import RevocationReason
from app.repositories import auth_sessions, users
from app.repositories.auth_sessions import RotationStatus
from app.schemas.auth import UserRead
from app.services import throttle_service as throttle
from app.services.throttle_service import Key, Scope

_UNKNOWN_IP = "0.0.0.0"


class RefreshConflict(Conflict):
    code = "refresh_conflict"
    detail = "This session was refreshed concurrently. Retry with the latest cookie."


@dataclass(frozen=True, slots=True)
class IssuedTokens:
    """Result of a successful login or refresh. ``refresh_token`` goes into an HttpOnly
    cookie and never into a response body."""

    user_id: uuid.UUID
    session_id: uuid.UUID
    access_token: str
    access_expires_at: datetime
    refresh_token: str
    refresh_hash: str
    user: UserRead | None = None


@dataclass(frozen=True, slots=True)
class ClientInfo:
    ip: str
    user_agent: str | None

    @property
    def inet(self) -> str | None:
        return None if self.ip == _UNKNOWN_IP else self.ip


# ------------------------------------------------------------------------ register


def register(*, email: str, password: str, full_name: str, preferred_language: str | None,
             client: ClientInfo, session_factory: SessionFactory | None = None) -> UserRead:
    ip_key = Key.of(Scope.REGISTER_IP, client.ip)
    with anonymous_session(session_factory=session_factory) as db:
        throttle.ensure_not_blocked(db, ip_key)
    # Every attempt counts (not only failures): limits mass account creation per IP.
    throttle.record(ip_key, session_factory=session_factory)

    password_hash = hash_password(password)
    try:
        with anonymous_session(session_factory=session_factory) as db:
            user_id = users.register(db, email=email, password_hash=password_hash,
                                     full_name=full_name, preferred_language=preferred_language)
    except DBAPIError as exc:
        if isinstance(exc.orig, pg.UniqueViolation):
            raise Conflict("An account with this e-mail address already exists.",
                           code="email_unavailable") from exc
        raise
    with user_session(user_id, session_factory=session_factory) as db:
        return UserRead.model_validate(users.get(db, user_id))


# ------------------------------------------------------------------------ login


def login(*, email: str, password: str, client: ClientInfo,
          session_factory: SessionFactory | None = None) -> IssuedTokens:
    s = get_settings()
    account_key = Key.of(Scope.LOGIN_ACCOUNT, email)
    ip_key = Key.of(Scope.LOGIN_IP, client.ip)

    with anonymous_session(session_factory=session_factory) as db:
        throttle.ensure_not_blocked(db, account_key, ip_key)
        record = users.get_login_record(db, email)

    # Always one Argon2 verification (dummy hash for unknown e-mails): no timing oracle.
    valid = verify_password(password, record.password_hash if record else None)
    if not valid or record is None or not record.is_active:
        throttle.record(account_key, ip_key, session_factory=session_factory)
        raise InvalidCredentials()  # identical for unknown e-mail, bad password, inactive

    rehash = hash_password(password) if password_needs_rehash(record.password_hash) else None
    raw, refresh_hash = new_refresh_token()
    now = datetime.now(UTC)
    with user_session(record.user_id, session_factory=session_factory) as db:
        session_id = auth_sessions.create(
            db, user_id=record.user_id, refresh_hash=refresh_hash,
            refresh_expires_at=now + s.refresh_idle_ttl,
            session_expires_at=now + s.refresh_absolute_ttl,
            user_agent=(client.user_agent or None) and client.user_agent[:512],
            ip_address=client.inet,
        )
        throttle.reset(db, account_key)
        users.record_login(db, record.user_id, rehash)
        user = UserRead.model_validate(users.get(db, record.user_id))
        access_token, access_expires = create_access_token(record.user_id, session_id)

    return IssuedTokens(record.user_id, session_id, access_token, access_expires, raw,
                        refresh_hash, user)


# ------------------------------------------------------------------------ refresh


def refresh(*, refresh_token: str, session_factory: SessionFactory | None = None) -> IssuedTokens:
    s = get_settings()
    new_raw, new_hash = new_refresh_token()
    issued: IssuedTokens | None = None
    with anonymous_session(session_factory=session_factory) as db:
        result = auth_sessions.rotate(
            db, old_hash=hash_refresh_token(refresh_token), new_hash=new_hash,
            new_expires_at=datetime.now(UTC) + s.refresh_idle_ttl,
            grace=timedelta(seconds=s.refresh_reuse_grace_seconds),
        )
        if result.status is RotationStatus.ROTATED:
            assert result.user_id and result.session_id
            # Inside the transaction: if signing fails, the rotation is rolled back and
            # the presented refresh token stays valid.
            access_token, access_expires = create_access_token(result.user_id, result.session_id)
            issued = IssuedTokens(result.user_id, result.session_id, access_token,
                                  access_expires, new_raw, new_hash)
    # Non-rotated outcomes commit first (a detected reuse must stay revoked), then fail.
    if issued is not None:
        return issued
    if result.status is RotationStatus.CONFLICT:
        raise RefreshConflict()
    raise InvalidSession()


# ------------------------------------------------------------------------ logout


def logout(*, refresh_token: str | None, user_id: uuid.UUID | None, session_id: uuid.UUID | None,
           session_factory: SessionFactory | None = None) -> None:
    if refresh_token:
        with anonymous_session(session_factory=session_factory) as db:
            auth_sessions.revoke_by_refresh(db, hash_refresh_token(refresh_token),
                                            RevocationReason.LOGOUT.value)
    if user_id and session_id:
        with user_session(user_id, session_factory=session_factory) as db:
            auth_sessions.revoke(db, session_id, RevocationReason.LOGOUT.value)


def logout_all(db: Session) -> int:
    """Runs in the caller's verified user session (including the current login session)."""
    return auth_sessions.revoke_all(db, except_session_id=None,
                                    reason=RevocationReason.LOGOUT_ALL.value)


# ------------------------------------------------------------------------ password change


class InvalidCurrentPassword(Forbidden):
    code = "invalid_current_password"
    detail = "The current password is incorrect."


class PasswordUnchanged(AppError):
    status, code, detail = 422, "password_unchanged", "The new password must differ from the current one."


def change_password(*, user_id: uuid.UUID, session_id: uuid.UUID, current_password: str,
                    new_password: str, session_factory: SessionFactory | None = None) -> int:
    """Returns the number of other sessions revoked. The calling session stays signed in."""
    key = Key.of(Scope.PASSWORD_USER, str(user_id))
    with user_session(user_id, session_factory=session_factory) as db:
        if not auth_sessions.is_active(db, session_id):
            raise InvalidSession()
        throttle.ensure_not_blocked(db, key)
        current_hash = users.get_password_hash(db, user_id)

    if not verify_password(current_password, current_hash):
        throttle.record(key, session_factory=session_factory)
        raise InvalidCurrentPassword()
    if verify_password(new_password, current_hash):
        raise PasswordUnchanged()

    new_hash = hash_password(new_password)
    with user_session(user_id, session_factory=session_factory) as db:
        if not auth_sessions.is_active(db, session_id):  # revoked meanwhile
            raise InvalidSession()
        users.set_password_hash(db, user_id, new_hash)
        revoked = auth_sessions.revoke_all(db, except_session_id=session_id,
                                           reason=RevocationReason.PASSWORD_CHANGE.value)
        throttle.reset(db, key)
    return revoked
