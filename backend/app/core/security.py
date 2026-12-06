"""Password hashing, JWT access tokens, opaque refresh tokens and HMAC helpers."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import Settings, get_settings

JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_TYPE = "access"


# ------------------------------------------------------------------------ passwords


@lru_cache
def _hasher() -> PasswordHasher:
    s = get_settings()
    return PasswordHasher(
        time_cost=s.argon2_time_cost,
        memory_cost=s.argon2_memory_cost_kib,
        parallelism=s.argon2_parallelism,
    )


@lru_cache
def _dummy_hash() -> str:
    # Verified against when the account does not exist, so response time does not reveal it.
    return _hasher().hash(secrets.token_urlsafe(32))


def hash_password(password: str) -> str:
    return _hasher().hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    """Constant-work verification: always performs one Argon2 verification."""
    try:
        return _hasher().verify(password_hash or _dummy_hash(), password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    try:
        return _hasher().check_needs_rehash(password_hash)
    except InvalidHashError:
        return True


# ------------------------------------------------------------------------ access tokens


class InvalidTokenError(Exception):
    """Any problem with an access token. Callers must not leak the reason to clients."""


@dataclass(frozen=True, slots=True)
class AccessTokenClaims:
    user_id: uuid.UUID
    session_id: uuid.UUID
    token_id: str
    expires_at: datetime


def create_access_token(
    user_id: uuid.UUID, session_id: uuid.UUID, settings: Settings | None = None
) -> tuple[str, datetime]:
    s = settings or get_settings()
    now = datetime.now(UTC)
    expires = now + s.access_token_ttl
    claims = {
        "iss": s.jwt_issuer,
        "aud": s.jwt_audience,
        "sub": str(user_id),
        "sid": str(session_id),
        "jti": secrets.token_urlsafe(16),
        "typ": ACCESS_TOKEN_TYPE,
        "iat": int(now.timestamp()),
        "nbf": int(now.timestamp()),
        "exp": int(expires.timestamp()),
    }
    token = jwt.encode(claims, s.jwt_secret.get_secret_value(), algorithm=JWT_ALGORITHM)
    return token, expires


def decode_access_token(token: str, settings: Settings | None = None) -> AccessTokenClaims:
    s = settings or get_settings()
    try:
        claims = jwt.decode(
            token,
            s.jwt_secret.get_secret_value(),
            algorithms=[JWT_ALGORITHM],  # pinned: rejects alg=none and algorithm confusion
            audience=s.jwt_audience,
            issuer=s.jwt_issuer,
            options={"require": ["exp", "iat", "nbf", "iss", "aud", "sub", "sid", "jti", "typ"]},
            leeway=5,
        )
        if claims["typ"] != ACCESS_TOKEN_TYPE:
            raise InvalidTokenError("wrong token type")
        return AccessTokenClaims(
            user_id=uuid.UUID(claims["sub"]),
            session_id=uuid.UUID(claims["sid"]),
            token_id=claims["jti"],
            expires_at=datetime.fromtimestamp(claims["exp"], UTC),
        )
    except (jwt.PyJWTError, ValueError, KeyError, TypeError) as exc:
        raise InvalidTokenError(str(exc)) from exc


# ------------------------------------------------------------------------ refresh tokens


def new_refresh_token() -> tuple[str, str]:
    """Returns (raw token for the cookie, SHA-256 hex digest for the database)."""
    raw = secrets.token_urlsafe(32)  # 256 bits
    return raw, hash_refresh_token(raw)


def hash_refresh_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


# ------------------------------------------------------------------------ HMAC helpers


def _subkey(purpose: str, settings: Settings | None = None) -> bytes:
    s = settings or get_settings()
    return hmac.new(s.hmac_secret.get_secret_value().encode(), purpose.encode(), hashlib.sha256).digest()


def csrf_token_for(refresh_hash: str, settings: Settings | None = None) -> str:
    """CSRF token bound to the current refresh token (signed double-submit)."""
    return hmac.new(_subkey("csrf", settings), refresh_hash.encode(), hashlib.sha256).hexdigest()


def csrf_token_valid(presented: str | None, refresh_hash: str, settings: Settings | None = None) -> bool:
    if not presented:
        return False
    return hmac.compare_digest(presented, csrf_token_for(refresh_hash, settings))


def throttle_key(scope: str, identifier: str, settings: Settings | None = None) -> str:
    """Keyed hash: the database never sees raw e-mail addresses or IPs."""
    return hmac.new(
        _subkey("throttle", settings), f"{scope}:{identifier}".encode(), hashlib.sha256
    ).hexdigest()
