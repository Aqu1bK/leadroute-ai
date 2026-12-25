"""Application settings.

Every value comes from the environment, or from a `.env` file at the repository
root, so the same code runs unchanged in each environment.
"""

from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Final

from pydantic_settings import BaseSettings, SettingsConfigDict
from starlette.requests import Request

# This file is app/config.py, three levels below the repository root.
REPO_ROOT: Final = Path(__file__).resolve().parents[3]


class Environment(StrEnum):
    """Where this process runs."""

    LOCAL = "local"
    STAGING = "staging"
    PRODUCTION = "production"


class LogLevel(StrEnum):
    """Log levels, named as in the standard library."""

    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class LogFormat(StrEnum):
    """Rendering of log lines."""

    CONSOLE = "console"
    JSON = "json"


class Settings(BaseSettings):
    """Runtime configuration; environment variables override the defaults."""

    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        # The .env file also holds variables for later phases;
        # unknown keys are not errors.
        extra="ignore",
    )

    environment: Environment = Environment.LOCAL
    log_level: LogLevel = LogLevel.INFO
    log_format: LogFormat = LogFormat.CONSOLE

    # ---- Database (Phase 3) ----
    # Two connections, per decision D-4 (2026-12-20) and ADR-004: the API runs as the
    # RLS-bound role `leadroute_app` (database_url); migrations and the seed script run
    # through the administrative role (owner_database_url). The defaults are throwaway
    # credentials for the local Docker container and CI's service container
    # (`postgres:postgres` on localhost:5432); real deployments override both here.
    database_url: str = (
        "postgresql+psycopg://leadroute_app:leadroute@localhost:5432/postgres"
    )
    owner_database_url: str = (
        "postgresql+psycopg://postgres:postgres@localhost:5432/postgres"
    )

    # ---- Identity (Phase 4) ----
    # Better Auth's BASE_URL: the expected issuer AND audience of every JWT (P4-3),
    # and the base of its JWKS endpoint.
    better_auth_url: str = "http://localhost:3000"

    # ---- Enrichment providers (Phase 6, BYOK, P6-4/P6-7) ----
    # The cheap configuration is the default everywhere (decision P6-7): Apollo
    # reveal flags off (1 credit vs up to 9 per person), Tavily on basic depth
    # (1 credit vs 2), Hunter's test key in tests only.
    apollo_api_key: str = ""
    hunter_api_key: str = ""
    tavily_api_key: str = ""
    apollo_reveal_phone_number: bool = False
    apollo_reveal_personal_emails: bool = False
    tavily_search_depth: str = "basic"
    # Optional X-Credit-Budget value for Hunter (decision P6-7): a run cannot
    # overspend past the budget the header names.
    hunter_credit_budget: str = ""
    # ADR-009 re-drive sweeper bounds (Phase 6 pre-decision).
    redrive_max_leads: int = 25
    redrive_min_age_minutes: int = 10

    # ---- LLM scoring (Phase 7, P7-1/P7-2 as amended 2026-12-25) ----
    # Any OpenAI-compatible server: local Ollama by default (its API key value is
    # ignored), cloud endpoints by swapping base_url + key in the environment.
    # `llm_model` names the pulled local model — override per machine (the
    # default is a common 8B-class fit; the user confirms their local pull).
    llm_base_url: str = "http://localhost:11434/v1"
    llm_api_key: str = "ollama"
    llm_model: str = "llama3.1:8b"
    # Temperature 0 everywhere: scoring must be reproducible for Phase 10's
    # regression harness (recorded 2026-12-25).
    llm_temperature: float = 0.0
    # Ollama cloud does not support structured outputs (official docs, verified
    # 2026-12-25): local True (response_format json_schema constrains output);
    # cloud deployments set False — prompt-only best-effort, with the Pydantic
    # schema + retry-once as the primary defense.
    llm_json_schema_response_format: bool = True

    # ---- Intake (Phase 5) ----
    # Development fallback for tenants without their own webhook secret: unsigned
    # and fallback-signed webhooks are accepted in the local environment only
    # (FR-1's "optional HMAC"). Production requires per-tenant secrets — no
    # fallback (decision PM-1, tied to A24's production guard).
    webhook_hmac_secret: str = ""


@lru_cache
def get_settings() -> Settings:
    """Read the environment once per process."""
    return Settings()


def get_app_settings(request: Request) -> Settings:
    """The settings this application instance was built with."""
    settings: Settings = request.app.state.settings
    return settings
