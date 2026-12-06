"""Authentication state: login sessions, rotating refresh tokens, login throttling.

None of these tables is company-scoped. RLS is enabled and FORCED on all three; the
application role has no INSERT/UPDATE/DELETE privilege - every write goes through the
SECURITY DEFINER functions of migration 0010 (see docs/database.md section 10).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    PrimaryKeyConstraint,
    String,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAtMixin, UUIDPrimaryKeyMixin, enum_check


class RevocationReason(StrEnum):
    LOGOUT = "logout"
    LOGOUT_ALL = "logout_all"
    PASSWORD_CHANGE = "password_change"
    REUSE_DETECTED = "reuse_detected"
    ADMIN = "admin"


class ThrottleScope(StrEnum):
    LOGIN_ACCOUNT = "login_account"
    LOGIN_IP = "login_ip"
    REGISTER_IP = "register_ip"
    PASSWORD_USER = "password_user"


class AuthSession(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """One login. Access tokens carry its id (``sid``) and are rejected as soon as the
    session is revoked or expired."""

    __tablename__ = "auth_sessions"
    __table_args__ = (
        Index("ix_auth_sessions_active_user", "user_id", postgresql_where=text("revoked_at IS NULL")),
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
        CheckConstraint("(revoked_at IS NULL) = (revoked_reason IS NULL)", name="revocation_pair"),
        CheckConstraint(
            "revoked_reason IS NULL OR revoked_reason IN "
            "('logout', 'logout_all', 'password_change', 'reuse_detected', 'admin')",
            name="revoked_reason_valid",
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    last_used_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # Absolute lifetime cap; refresh never extends past it.
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_reason: Mapped[str | None] = mapped_column(String(32))
    user_agent: Mapped[str | None] = mapped_column(String(512))
    ip_address: Mapped[str | None] = mapped_column(INET)


class RefreshToken(UUIDPrimaryKeyMixin, Base):
    """Opaque refresh token; only its SHA-256 hash is stored. Single use: rotation marks
    it ``used_at`` and links ``replaced_by_id``. Presenting a used token after the grace
    period revokes the whole session (theft detection)."""

    __tablename__ = "refresh_tokens"
    __table_args__ = (
        Index("ix_refresh_tokens_session_id", "session_id"),
        CheckConstraint("length(token_hash) = 64", name="token_hash_sha256_hex"),
        CheckConstraint("expires_at > issued_at", name="expires_after_issue"),
        CheckConstraint("replaced_by_id IS NULL OR used_at IS NOT NULL", name="replaced_implies_used"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("auth_sessions.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    issued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    replaced_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("refresh_tokens.id", ondelete="SET NULL")
    )


class AuthThrottle(Base):
    """Failure counter per (scope, HMAC of identifier). Raw e-mails and IPs are never
    stored. Blocks are temporary and escalate exponentially up to a configured cap."""

    __tablename__ = "auth_throttle"
    __table_args__ = (
        PrimaryKeyConstraint("scope", "key_hash"),
        Index("ix_auth_throttle_updated_at", "updated_at"),
        enum_check("scope", ThrottleScope),
        CheckConstraint("length(key_hash) = 64", name="key_hash_hex"),
        CheckConstraint("failure_count >= 0", name="failure_count_non_negative"),
        CheckConstraint("block_level >= 0", name="block_level_non_negative"),
    )

    scope: Mapped[str] = mapped_column(String(32), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    window_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    failure_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    block_level: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    blocked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
