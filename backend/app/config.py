"""Application settings, read from the environment (and `.env` when present).

The defaults point at the local docker compose Postgres (port 5544) so that a fresh
clone works without a `.env`. Production sets every value explicitly.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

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

    # --- Model ---------------------------------------------------------------------
    # LLM_PROVIDER: "auto" uses Gemini when GEMINI_API_KEY is set and FakeLLM otherwise;
    # "fake" forces the recorded/scripted FakeLLM; "gemini" requires a key.
    llm_provider: Literal["auto", "gemini", "fake"] = "auto"
    gemini_api_key: str = ""
    gemini_model_agent: str = "gemini-3.8-flash"
    gemini_model_fast: str = "gemini-3.1-flash-lite"
    # Requests per minute per model tier (token bucket), and retry policy.
    llm_rpm_agent: int = 10
    llm_rpm_fast: int = 15
    llm_max_retries: int = 4
    llm_timeout_s: float = 60.0
    # Estimated USD per million tokens (input, output) for the cost column; the free
    # tier costs nothing, the estimate shows what the same traffic would cost on paid.
    llm_price_agent_in: float = 0.30
    llm_price_agent_out: float = 2.50
    llm_price_fast_in: float = 0.10
    llm_price_fast_out: float = 0.40

    # --- Mail -----------------------------------------------------------------------
    # "local" is the DB-backed LocalMailbox; "gmail" uses the Gmail API with an OAuth
    # refresh token for GMAIL_ADDRESS.
    mail_provider: Literal["local", "gmail"] = "local"
    gmail_client_id: str = ""
    gmail_client_secret: str = ""
    gmail_refresh_token: str = ""
    gmail_address: str = ""

    # --- Telegram ---------------------------------------------------------------------
    # The bot refuses to start without a token. The username builds the link
    # `https://t.me/<username>?start=<token>`; the webhook secret is checked against the
    # `X-Telegram-Bot-Api-Secret-Token` header (an empty secret refuses every webhook call).
    telegram_bot_token: str = ""
    telegram_bot_username: str = ""
    telegram_webhook_secret: str = ""

    # --- Web, jobs ------------------------------------------------------------------
    session_secret: str = "dev-only-session-secret-change-me"
    session_max_age_s: int = 7 * 24 * 3600
    session_cookie_secure: bool = False
    job_secret: str = "dev-only-job-secret"
    cors_origins: str = "http://localhost:3077"

    timezone: str = "Africa/Addis_Ababa"


@lru_cache
def get_settings() -> Settings:
    return Settings()
