from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class FieldError(BaseModel):
    loc: list[Any] = Field(description="Location of the invalid field, e.g. ['body', 'email'].")
    msg: str
    type: str


class Problem(BaseModel):
    """RFC 9457 problem details. ``code`` is stable and machine readable."""

    type: str = "about:blank"
    title: str
    status: int
    detail: str
    code: str = Field(examples=["invalid_credentials", "company_access_denied", "permission_denied"])
    errors: list[FieldError] | None = None
