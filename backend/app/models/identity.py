"""Identity, tenancy and role-based access control."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    PrimaryKeyConstraint,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import (
    Base,
    CreatedAtMixin,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    enum_check,
    tenant_fk,
    tenant_key,
)


class CompanyStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"


class MembershipStatus(StrEnum):
    ACTIVE = "active"
    DISABLED = "disabled"


class Language(StrEnum):
    FR = "fr"
    EN = "en"
    AR = "ar"


# ---------------------------------------------------------------- global (not tenant) tables


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A person. Global: one user may belong to several companies through memberships.
    Created only through app.register_user(); RLS limits visibility to the user
    themselves and to members of the current company."""

    __tablename__ = "users"
    __table_args__ = (
        Index("uq_users_email_lower", text("lower(email)"), unique=True),
        CheckConstraint("position('@' in email) > 1", name="email_format"),
        CheckConstraint("length(btrim(full_name)) > 0", name="full_name_not_blank"),
        # Modular-crypt format ($argon2id$..., $2b$...): a plaintext password cannot be stored.
        CheckConstraint(
            "password_hash LIKE '$%' AND length(password_hash) >= 50", name="password_hash_format"
        ),
        CheckConstraint(
            "preferred_language IS NULL OR preferred_language IN ('fr', 'en', 'ar')",
            name="preferred_language_valid",
        ),
    )

    email: Mapped[str] = mapped_column(String(320), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    preferred_language: Mapped[str | None] = mapped_column(String(8))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    # Platform (SaaS operator) super administrator. Not a company role.
    is_platform_admin: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    memberships: Mapped[list[CompanyMembership]] = relationship(
        back_populates="user",
        primaryjoin="User.id == foreign(CompanyMembership.user_id)",
    )


class Company(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A tenant. Created only through app.create_company_with_owner()."""

    __tablename__ = "companies"
    __table_args__ = (
        CheckConstraint("length(btrim(name)) > 0", name="name_not_blank"),
        CheckConstraint("slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name="slug_format"),
        CheckConstraint("country ~ '^[A-Z]{2}$'", name="country_iso2"),
        CheckConstraint("default_language IN ('fr', 'en', 'ar')", name="default_language_valid"),
        enum_check("status", CompanyStatus),
    )

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(63), nullable=False, unique=True)
    country: Mapped[str] = mapped_column(String(2), nullable=False, server_default="TN")
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, server_default="Africa/Tunis")
    default_language: Mapped[str] = mapped_column(String(8), nullable=False, server_default="fr")
    status: Mapped[str] = mapped_column(String(32), nullable=False, server_default="active")


class Permission(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Global permission catalogue, maintained by the seed script."""

    __tablename__ = "permissions"
    __table_args__ = (CheckConstraint("code ~ '^[a-z_]+\\.[a-z_]+$'", name="code_format"),)

    code: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(String(255), nullable=False)


class SystemRoleTemplate(TimestampMixin, Base):
    """Blueprint for the system roles copied into every company (seeded)."""

    __tablename__ = "system_role_templates"
    __table_args__ = (CheckConstraint("key ~ '^[a-z_]+$'", name="key_format"),)

    key: Mapped[str] = mapped_column(String(50), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str] = mapped_column(String(255), nullable=False)


class SystemRoleTemplatePermission(Base):
    __tablename__ = "system_role_template_permissions"

    template_key: Mapped[str] = mapped_column(
        String(50), ForeignKey("system_role_templates.key", ondelete="CASCADE"), primary_key=True
    )
    permission_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True
    )


class PasswordResetToken(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Only a hash of the token is stored. Global (user-scoped, not company-scoped)."""

    __tablename__ = "password_reset_tokens"
    __table_args__ = (
        CheckConstraint("length(token_hash) >= 32", name="token_hash_length"),
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
        Index("ix_password_reset_tokens_user_id", "user_id"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ---------------------------------------------------------------------- tenant tables


class Role(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """A company's role. System roles (is_system) are copied from templates when the
    company is created; RLS prevents the application from editing or deleting them."""

    __tablename__ = "roles"
    __table_args__ = (
        tenant_key(),
        UniqueConstraint("company_id", "template_key"),
        Index("uq_roles_company_id_name_lower", "company_id", text("lower(name)"), unique=True),
        CheckConstraint("is_system = (template_key IS NOT NULL)", name="system_role_has_template"),
        CheckConstraint("length(btrim(name)) > 0", name="name_not_blank"),
    )

    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(String(255))
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    template_key: Mapped[str | None] = mapped_column(
        String(50), ForeignKey("system_role_templates.key", ondelete="RESTRICT")
    )


class RolePermission(TenantMixin, CreatedAtMixin, Base):
    __tablename__ = "role_permissions"
    __table_args__ = (
        PrimaryKeyConstraint("role_id", "permission_id"),
        tenant_fk("role_id", "roles", ondelete="CASCADE"),
        Index("ix_role_permissions_company_id_role_id", "company_id", "role_id"),
        Index("ix_role_permissions_permission_id", "permission_id"),
    )

    role_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    permission_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("permissions.id", ondelete="RESTRICT"), nullable=False
    )


class CompanyMembership(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """A user's membership in a company; carries exactly one role."""

    __tablename__ = "company_memberships"
    __table_args__ = (
        tenant_key(),
        UniqueConstraint("company_id", "user_id"),
        tenant_fk("role_id", "roles"),
        Index("ix_company_memberships_user_id", "user_id"),
        Index("ix_company_memberships_company_id_role_id", "company_id", "role_id"),
        enum_check("status", MembershipStatus),
        CheckConstraint(
            "(status = 'disabled') = (disabled_at IS NOT NULL)", name="disabled_at_consistent"
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    role_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, server_default="active")
    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship(
        back_populates="memberships",
        primaryjoin="User.id == foreign(CompanyMembership.user_id)",
    )
    role: Mapped[Role] = relationship(primaryjoin="Role.id == foreign(CompanyMembership.role_id)")


class CompanyInvitation(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """Pending invitation. Only the token hash is stored; acceptance goes through
    app.accept_company_invitation()."""

    __tablename__ = "company_invitations"
    __table_args__ = (
        tenant_key(),
        tenant_fk("role_id", "roles"),
        tenant_fk("invited_by_membership_id", "company_memberships"),
        tenant_fk("accepted_membership_id", "company_memberships"),
        Index(
            "uq_company_invitations_pending_email",
            "company_id",
            text("lower(email)"),
            unique=True,
            postgresql_where=text("accepted_at IS NULL AND revoked_at IS NULL"),
        ),
        CheckConstraint("position('@' in email) > 1", name="email_format"),
        CheckConstraint("length(token_hash) >= 32", name="token_hash_length"),
        CheckConstraint(
            "(accepted_at IS NULL) = (accepted_membership_id IS NULL)", name="acceptance_consistent"
        ),
        CheckConstraint("NOT (accepted_at IS NOT NULL AND revoked_at IS NOT NULL)", name="single_outcome"),
    )

    email: Mapped[str] = mapped_column(String(320), nullable=False)
    role_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    invited_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    token_hash: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CompanyCounter(TenantMixin, Base):
    """Per-company, per-year sequence used for human references (WO-2026-000001).
    Written only by app.next_reference() under a row lock."""

    __tablename__ = "company_counters"
    __table_args__ = (
        PrimaryKeyConstraint("company_id", "counter_key", "year"),
        CheckConstraint("last_value >= 0", name="last_value_non_negative"),
    )

    counter_key: Mapped[str] = mapped_column(String(32), nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    last_value: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")


# Re-exported for convenience in type hints.
__all__ = [
    "Company",
    "CompanyCounter",
    "CompanyInvitation",
    "CompanyMembership",
    "CompanyStatus",
    "Language",
    "MembershipStatus",
    "PasswordResetToken",
    "Permission",
    "Role",
    "RolePermission",
    "SystemRoleTemplate",
    "SystemRoleTemplatePermission",
    "User",
]
