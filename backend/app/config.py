"""Application settings, read from the environment (and `.env` when present).

The defaults point at the local docker compose Postgres (port 5544) so that a fresh
clone works without a `.env`. Production sets every value explicitly.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

LOCAL_APP_URL = "postgresql+psycopg://pharmacy_app:pharmacy_app@localhost:5544/pharmacy"
LOCAL_ADMIN_URL = "postgresql+psycopg://pharmacy:pharmacy@localhost:5544/pharmacy"
LOCAL_TEST_APP_URL = "postgresql+psycopg://pharmacy_app:pharmacy_app@localhost:5544/pharmacy_test"
LOCAL_TEST_ADMIN_URL = "postgresql+psycopg://pharmacy:pharmacy@localhost:5544/pharmacy_test"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    # Runtime connection: a restricted role that is subject to row-level security.
    database_url: str = LOCAL_APP_URL
    # Owner connection: used only by Alembic and `app.dbsetup`.
    migration_database_url: str = LOCAL_ADMIN_URL
    # Test databases (reset by the test suite).
    test_database_url: str = LOCAL_TEST_APP_URL
    test_migration_database_url: str = LOCAL_TEST_ADMIN_URL
    # Name and password of the restricted role that `app.dbsetup` creates locally.
    app_db_role: str = "pharmacy_app"
    app_db_password: str = "pharmacy_app"

    # Demo users created by the seed (local demo only; override in `.env`).
    demo_owner_password: str = "selam-owner-demo"
    demo_staff_password: str = "selam-staff-demo"

    # Model configuration (used from Phase 2 on).
    gemini_api_key: str = ""
    gemini_model_agent: str = "gemini-3.8-flash"
    gemini_model_fast: str = "gemini-3.1-flash-lite"

    timezone: str = "Africa/Addis_Ababa"


@lru_cache
def get_settings() -> Settings:
    return Settings()
