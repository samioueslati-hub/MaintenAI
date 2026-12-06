from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints, model_validator

from app.schemas.auth import LanguageCode


class CompanyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=200)
    slug: str = Field(min_length=2, max_length=63, pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$",
                      description="Lower-case letters, digits and single hyphens.")
    country: str = Field(default="TN", pattern=r"^[A-Z]{2}$", description="ISO 3166-1 alpha-2.")
    timezone: str = Field(default="Africa/Tunis", max_length=64, description="IANA time zone.")
    default_language: LanguageCode = "fr"


class CompanyUpdate(BaseModel):
    """Company profile and settings. ``slug`` and ``status`` are not editable here."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=200)
    country: str | None = Field(default=None, pattern=r"^[A-Z]{2}$", description="ISO 3166-1 alpha-2.")
    timezone: str | None = Field(default=None, max_length=64, description="IANA time zone.")
    default_language: LanguageCode | None = None

    @model_validator(mode="after")
    def _not_empty(self) -> CompanyUpdate:
        if not self.model_fields_set:
            raise ValueError("at least one field must be provided")
        for name in self.model_fields_set:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class CompanyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    country: str
    timezone: str
    default_language: LanguageCode
    status: Literal["active", "suspended"]
    created_at: datetime


class RoleSummary(BaseModel):
    id: uuid.UUID
    name: str
    is_system: bool
    template_key: str | None


class MembershipRead(BaseModel):
    """One entry of the company picker. The role is deliberately absent: a company's roles
    are only readable inside a verified tenant context (GET /companies/{id}/context)."""

    membership_id: uuid.UUID
    status: Literal["active", "disabled"]
    joined_at: datetime
    company: CompanyRead


class CompanyContextRead(BaseModel):
    """The caller's verified context inside one company (used to filter navigation)."""

    company: CompanyRead
    membership_id: uuid.UUID
    role: RoleSummary
    permissions: list[str] = Field(description="Sorted permission codes granted by the role.")


# ------------------------------------------------------------------------ roles


PermissionCode = Annotated[str, StringConstraints(pattern=r"^[a-z_]+\.[a-z_]+$", max_length=100)]


class PermissionRead(BaseModel):
    code: str
    description: str


class RoleRead(RoleSummary):
    description: str | None
    permissions: list[str] = Field(description="Sorted permission codes.")
    member_count: int = Field(description="Memberships (active or disabled) holding this role.")


class RoleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=255)
    permissions: list[PermissionCode] = Field(default_factory=list, max_length=100)


class RoleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=255)
    permissions: list[PermissionCode] | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def _not_empty(self) -> RoleUpdate:
        if not self.model_fields_set:
            raise ValueError("at least one field must be provided")
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("name cannot be null")
        if "permissions" in self.model_fields_set and self.permissions is None:
            raise ValueError("permissions cannot be null")
        return self


# ------------------------------------------------------------------------ members


class MemberRead(BaseModel):
    membership_id: uuid.UUID
    user_id: uuid.UUID
    email: str
    full_name: str
    status: Literal["active", "disabled"]
    joined_at: datetime
    disabled_at: datetime | None
    role: RoleSummary


class MemberUpdate(BaseModel):
    """Change a member's role and/or status. You cannot modify your own membership."""

    model_config = ConfigDict(extra="forbid")

    role_id: uuid.UUID | None = None
    status: Literal["active", "disabled"] | None = None

    @model_validator(mode="after")
    def _not_empty(self) -> MemberUpdate:
        if self.role_id is None and self.status is None:
            raise ValueError("provide role_id and/or status")
        return self


# ------------------------------------------------------------------------ invitations

InvitationStatus = Literal["pending", "accepted", "revoked", "expired"]


class InvitationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    email: EmailStr = Field(max_length=320)
    role_id: uuid.UUID
    expires_in_days: int | None = Field(default=None, ge=1, le=30,
                                        description="Defaults to the server setting (7 days).")


class InvitationRead(BaseModel):
    id: uuid.UUID
    email: str
    role: RoleSummary
    status: InvitationStatus
    invited_by_membership_id: uuid.UUID | None
    expires_at: datetime
    accepted_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime


class InvitationCreated(InvitationRead):
    token: str = Field(description="Shown ONCE. Only its hash is stored; it cannot be retrieved later.")
    accept_url: str | None = Field(description="Link to share with the invitee (token in the URL fragment).")


class InvitationAccept(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    token: str = Field(min_length=20, max_length=256)
