"""Environment-based configuration. No secrets live in code; see backend/.env.example."""

from functools import lru_cache

from pydantic import Field, PostgresDsn
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MAINTENAI_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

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


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
