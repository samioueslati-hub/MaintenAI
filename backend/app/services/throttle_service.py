"""Brute-force protection backed by the auth_throttle table.

Keys are HMAC digests of ``scope:identifier`` so the table never holds raw e-mail
addresses or IP addresses. Blocks are temporary (base * 2^level, capped) - there are no
permanent lockouts. Every counter update commits in its own short transaction so a failed
login is counted even though the request then fails.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from app.core.config import Settings, get_settings
from app.core.errors import TooManyAttempts
from app.core.security import throttle_key
from app.db.tenant import SessionFactory, anonymous_session
from app.repositories import throttle as repo


class Scope(StrEnum):
    LOGIN_ACCOUNT = "login_account"
    LOGIN_IP = "login_ip"
    REGISTER_IP = "register_ip"
    PASSWORD_USER = "password_user"


@dataclass(frozen=True, slots=True)
class Key:
    scope: Scope
    hash: str

    @classmethod
    def of(cls, scope: Scope, identifier: str) -> Key:
        return cls(scope, throttle_key(scope.value, identifier.strip().lower()))


def _limits(scope: Scope, s: Settings) -> tuple[int, timedelta]:
    return {
        Scope.LOGIN_ACCOUNT: (s.login_account_max_failures, timedelta(seconds=s.login_window_seconds)),
        Scope.LOGIN_IP: (s.login_ip_max_failures, timedelta(seconds=s.login_window_seconds)),
        Scope.REGISTER_IP: (s.register_ip_max_attempts, timedelta(seconds=s.register_window_seconds)),
        Scope.PASSWORD_USER: (s.password_change_max_failures, timedelta(seconds=s.login_window_seconds)),
    }[scope]


def retry_after(until: datetime) -> int:
    return max(1, math.ceil((until - datetime.now(UTC)).total_seconds()))


def ensure_not_blocked(db, *keys: Key) -> None:
    """Raises 429 if any key is blocked. Runs inside the caller's transaction."""
    until = repo.blocked_until(db, [(k.scope.value, k.hash) for k in keys])
    if until is not None:
        raise TooManyAttempts(retry_after(until))


def record(*keys: Key, session_factory: SessionFactory | None = None) -> datetime | None:
    """Counts one event per key and commits immediately. Returns the latest block end if
    any key crossed its threshold."""
    s = get_settings()
    latest: datetime | None = None
    with anonymous_session(session_factory=session_factory) as db:
        for key in keys:
            threshold, window = _limits(key.scope, s)
            until = repo.hit(
                db, scope=key.scope.value, key=key.hash, window=window, threshold=threshold,
                base_block=timedelta(seconds=s.throttle_base_block_seconds),
                max_block=timedelta(seconds=s.throttle_max_block_seconds),
            )
            if until is not None and (latest is None or until > latest):
                latest = until
    return latest


def reset(db, key: Key) -> None:
    repo.reset(db, scope=key.scope.value, key=key.hash)
