from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    StringConstraints,
    field_validator,
)

from app.core.config import get_settings

LanguageCode = Literal["fr", "en", "ar"]


class _Strict(BaseModel):
    # No global whitespace stripping: passwords must reach the policy check unaltered.
    model_config = ConfigDict(extra="forbid")


Trimmed = Annotated[str, StringConstraints(strip_whitespace=True)]


def _check_password(value: SecretStr) -> SecretStr:
    raw = value.get_secret_value()
    if len(raw) < get_settings().password_min_length:
        raise ValueError(f"must be at least {get_settings().password_min_length} characters")
    if raw.strip() != raw:
        raise ValueError("must not start or end with whitespace")
    return value


class RegisterRequest(_Strict):
    email: EmailStr = Field(max_length=320)
    password: SecretStr = Field(max_length=128, description="10-128 characters.")
    full_name: Trimmed = Field(min_length=1, max_length=200)
    preferred_language: LanguageCode | None = None

    @field_validator("password")
    @classmethod
    def _password_policy(cls, value: SecretStr, info) -> SecretStr:
        _check_password(value)
        email = info.data.get("email")
        if email and value.get_secret_value().lower() == str(email).lower():
            raise ValueError("must not be the e-mail address")
        return value


class LoginRequest(_Strict):
    email: EmailStr = Field(max_length=320)
    password: SecretStr = Field(min_length=1, max_length=128)


class ChangePasswordRequest(_Strict):
    current_password: SecretStr = Field(min_length=1, max_length=128)
    new_password: SecretStr = Field(max_length=128)

    @field_validator("new_password")
    @classmethod
    def _password_policy(cls, value: SecretStr) -> SecretStr:
        return _check_password(value)


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    preferred_language: LanguageCode | None
    is_active: bool
    created_at: datetime


class TokenResponse(BaseModel):
    """The refresh token is NOT part of this body: it is set as an HttpOnly cookie,
    together with a readable CSRF cookie."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(description="Access token lifetime in seconds.")
    expires_at: datetime
    csrf_token: str = Field(description="Send as X-CSRF-Token on /auth/refresh and /auth/logout. "
                            "Also set as a readable cookie; it is not a credential on its own.")


class LoginResponse(TokenResponse):
    user: UserRead
