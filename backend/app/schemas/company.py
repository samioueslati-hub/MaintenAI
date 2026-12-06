from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.auth import LanguageCode


class CompanyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=200)
    slug: str = Field(min_length=2, max_length=63, pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$",
                      description="Lower-case letters, digits and single hyphens.")
    country: str = Field(default="TN", pattern=r"^[A-Z]{2}$", description="ISO 3166-1 alpha-2.")
    timezone: str = Field(default="Africa/Tunis", max_length=64, description="IANA time zone.")
    default_language: LanguageCode = "fr"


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
