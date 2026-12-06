"""Environment-based configuration. No secrets live in code; see backend/.env.example."""

from __future__ import annotations

import ipaddress
from datetime import timedelta
from enum import StrEnum
from functools import lru_cache
from typing import Annotated

from pydantic import Field, PostgresDsn, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_DEV_SECRET_MARKER = "dev-only-insecure"


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MAINTENAI_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: Environment = Environment.DEVELOPMENT

    # ------------------------------------------------------------------ database
    # Runtime role (maintenai_app): NOSUPERUSER, NOBYPASSRLS.
    database_url: PostgresDsn
    # Schema owner (maintenai_owner): migrations and seed only.
    migration_database_url: PostgresDsn
    test_database_name: str = "maintenai_test"
    # Tests only (optional): superuser URL for staging states the app cannot reach yet.
    test_superuser_url: PostgresDsn | None = None

    db_pool_size: int = Field(default=10, ge=1)
    db_max_overflow: int = Field(default=10, ge=0)
    db_pool_timeout_seconds: int = Field(default=30, ge=1)
    db_echo: bool = False

    # ------------------------------------------------------------------ secrets
    # Both must be >= 32 random bytes in production (python -c "import secrets;print(secrets.token_urlsafe(48))").
    jwt_secret: SecretStr = SecretStr(f"{_DEV_SECRET_MARKER}-jwt-secret-change-me-0123456789")
    # Keys the CSRF HMAC and the throttle-key HMAC (sub-keys are derived per purpose).
    hmac_secret: SecretStr = SecretStr(f"{_DEV_SECRET_MARKER}-hmac-secret-change-me-012345678")

    # ------------------------------------------------------------------ tokens
    jwt_issuer: str = "maintenai-api"
    jwt_audience: str = "maintenai-web"
    access_token_ttl_seconds: int = Field(default=900, ge=60, le=3600)
    refresh_idle_ttl_seconds: int = Field(default=14 * 86400, ge=3600)
    refresh_absolute_ttl_seconds: int = Field(default=30 * 86400, ge=3600)
    # Two tabs refreshing with the same token within this window => 409, no revocation.
    refresh_reuse_grace_seconds: int = Field(default=10, ge=0, le=120)

    # ------------------------------------------------------------------ passwords (Argon2id)
    argon2_time_cost: int = Field(default=3, ge=1)
    argon2_memory_cost_kib: int = Field(default=65536, ge=8192)
    argon2_parallelism: int = Field(default=4, ge=1)
    password_min_length: int = Field(default=10, ge=8)

    # ------------------------------------------------------------------ browser security
    cookie_secure: bool = True
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)
    api_prefix: str = "/api/v1"

    # ------------------------------------------------------------------ company management
    # Public URL of the web app, used to build invitation links (no trailing slash).
    # Empty: invitation responses carry only the raw token.
    frontend_url: str | None = None
    invitation_ttl_days: int = Field(default=7, ge=1, le=30)

    # ------------------------------------------------------------------ equipment documents
    # Local filesystem storage for uploaded files (an S3-compatible backend can replace it).
    storage_local_path: str = "var/storage"
    document_max_bytes: int = Field(default=25 * 1024 * 1024, ge=1024, le=200 * 1024 * 1024)
    # Largest request body for every other endpoint (JSON). Read once at startup.
    max_request_bytes: int = Field(default=1024 * 1024, ge=64 * 1024, le=16 * 1024 * 1024)

    # ------------------------------------------------------------------ rate limiting
    login_account_max_failures: int = Field(default=5, ge=1)
    login_ip_max_failures: int = Field(default=30, ge=1)
    login_window_seconds: int = Field(default=900, ge=1)
    register_ip_max_attempts: int = Field(default=10, ge=1)
    register_window_seconds: int = Field(default=3600, ge=1)
    password_change_max_failures: int = Field(default=5, ge=1)
    throttle_base_block_seconds: int = Field(default=60, ge=1)
    throttle_max_block_seconds: int = Field(default=900, ge=1)
    # Reverse proxies whose X-Forwarded-For is trusted (CIDRs). Empty = never trust XFF.
    trusted_proxies: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # ------------------------------------------------------------------ validation
    @field_validator("cors_origins", "trusted_proxies", mode="before")
    @classmethod
    def _split_csv(cls, value):
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("cors_origins")
    @classmethod
    def _explicit_origins(cls, value: list[str]) -> list[str]:
        for origin in value:
            if origin == "*" or "*" in origin:
                raise ValueError("CORS origins must be listed explicitly; wildcards are not allowed")
            if not origin.startswith(("http://", "https://")) or origin.endswith("/"):
                raise ValueError(f"invalid CORS origin {origin!r} (scheme://host[:port], no path)")
        return value

    @field_validator("frontend_url")
    @classmethod
    def _frontend_url(cls, value: str | None) -> str | None:
        if not value:
            return None
        if not value.startswith(("http://", "https://")) or value.endswith("/"):
            raise ValueError("frontend_url must be scheme://host[:port][/path] without a trailing slash")
        return value

    @field_validator("trusted_proxies")
    @classmethod
    def _valid_networks(cls, value: list[str]) -> list[str]:
        for network in value:
            ipaddress.ip_network(network, strict=False)
        return value

    @model_validator(mode="after")
    def _production_guards(self) -> Settings:
        if self.refresh_idle_ttl_seconds > self.refresh_absolute_ttl_seconds:
            raise ValueError("refresh_idle_ttl_seconds cannot exceed refresh_absolute_ttl_seconds")
        if self.throttle_base_block_seconds > self.throttle_max_block_seconds:
            raise ValueError("throttle_base_block_seconds cannot exceed throttle_max_block_seconds")
        for name in ("jwt_secret", "hmac_secret"):
            if "CHANGE_ME" in getattr(self, name).get_secret_value():
                raise ValueError(f"{name} still holds the .env.example placeholder")
        if self.environment is Environment.PRODUCTION:
            for name in ("jwt_secret", "hmac_secret"):
                secret = getattr(self, name).get_secret_value()
                if len(secret.encode()) < 32 or _DEV_SECRET_MARKER in secret:
                    raise ValueError(f"{name} must be a unique value of at least 32 bytes in production")
            if self.jwt_secret.get_secret_value() == self.hmac_secret.get_secret_value():
                raise ValueError("jwt_secret and hmac_secret must differ")
            if not self.cookie_secure:
                raise ValueError("cookie_secure must be true in production (HTTPS only)")
            if self.frontend_url and not self.frontend_url.startswith("https://"):
                raise ValueError("production frontend_url must use https://")
            if any(not origin.startswith("https://") for origin in self.cors_origins):
                raise ValueError("production CORS origins must use https://")
        return self

    # ------------------------------------------------------------------ derived
    @property
    def access_token_ttl(self) -> timedelta:
        return timedelta(seconds=self.access_token_ttl_seconds)

    @property
    def refresh_idle_ttl(self) -> timedelta:
        return timedelta(seconds=self.refresh_idle_ttl_seconds)

    @property
    def refresh_absolute_ttl(self) -> timedelta:
        return timedelta(seconds=self.refresh_absolute_ttl_seconds)

    @property
    def auth_path(self) -> str:
        return f"{self.api_prefix}/auth"

    @property
    def refresh_cookie_name(self) -> str:
        # __Secure- requires the Secure attribute; it allows a restricted Path.
        return "__Secure-mai_rt" if self.cookie_secure else "mai_rt"

    @property
    def csrf_cookie_name(self) -> str:
        # __Host- requires Secure, Path=/ and no Domain: cannot be planted by a subdomain.
        return "__Host-mai_csrf" if self.cookie_secure else "mai_csrf"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
