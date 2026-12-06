"""Start-up guards for security-relevant settings."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings

BASE = {"database_url": "postgresql+psycopg://u:p@localhost/db",
        "migration_database_url": "postgresql+psycopg://u:p@localhost/db"}
STRONG_A, STRONG_B = "a" * 48, "b" * 48


def make(**overrides) -> Settings:
    return Settings(_env_file=None, **{**BASE, **overrides})


@pytest.mark.parametrize(
    "overrides",
    [
        {"cors_origins": "*"},
        {"cors_origins": "https://*.example.com"},
        {"cors_origins": "https://app.example.com/"},
        {"jwt_secret": "CHANGE_ME"},
        {"trusted_proxies": "not-a-network"},
        {"frontend_url": "app.example.com"},
        {"frontend_url": "https://app.example.com/"},
        {"refresh_idle_ttl_seconds": 10 * 86400, "refresh_absolute_ttl_seconds": 5 * 86400},
    ],
)
def test_invalid_settings_rejected(overrides):
    with pytest.raises(ValidationError):
        make(**overrides)


@pytest.mark.parametrize(
    "overrides",
    [
        {},  # development default secrets
        {"jwt_secret": "short", "hmac_secret": STRONG_B},
        {"jwt_secret": STRONG_A, "hmac_secret": STRONG_A},
        {"jwt_secret": STRONG_A, "hmac_secret": STRONG_B, "cookie_secure": False},
        {"jwt_secret": STRONG_A, "hmac_secret": STRONG_B, "cors_origins": "http://app.example.com"},
        {"jwt_secret": STRONG_A, "hmac_secret": STRONG_B, "frontend_url": "http://app.example.com"},
    ],
)
def test_production_guards(overrides):
    with pytest.raises(ValidationError):
        make(environment="production", **overrides)


def test_valid_production_settings():
    s = make(environment="production", jwt_secret=STRONG_A, hmac_secret=STRONG_B,
             cors_origins="https://app.example.com,https://admin.example.com",
             trusted_proxies="10.0.0.0/8")
    assert s.cors_origins == ["https://app.example.com", "https://admin.example.com"]
    assert s.refresh_cookie_name == "__Secure-mai_rt" and s.csrf_cookie_name == "__Host-mai_csrf"
