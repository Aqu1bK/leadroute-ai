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
    # ---- LLM scoring (decision 2026-12-26: cloud free tier, no GPU dependency) ----
    # Two OpenAI-compatible providers, tried in order: Groq primary, OpenRouter
    # fallback. A provider is SKIPPED (not tried and failed) when its key is empty,
    # so a demo with one key still works. Local Ollama stays an option — point
    # llm_groq_base_url/model at it and set the key to any placeholder — but it is
    # not the default.
    #
    # Defaults below were VERIFIED on the providers' official pages on 2026-12-26
    # (see obsidian RESEARCH_LOG): the models are on each provider's supported
    # list, and the limits are the published free-tier figures.
    llm_groq_api_key: str = ""
    # On Groq's strict-mode supported list (console.groq.com/docs/structured-outputs).
    llm_groq_model: str = "openai/gpt-oss-20b"
    llm_openrouter_api_key: str = ""
    # Advertises response_format in /api/v1/models supported_parameters (checked
    # live 2026-12-26). A pinned id, never a "~…-latest" alias.
    llm_openrouter_model: str = "google/gemma-4-31b-it:free"
    llm_groq_base_url: str = "https://api.groq.com/openai/v1"
    llm_openrouter_base_url: str = "https://openrouter.ai/api/v1"
    # Temperature 0 everywhere: scoring must be reproducible for Phase 10's
    # regression harness (recorded 2026-12-25).
    llm_temperature: float = 0.0
    # Send response_format json_schema. True for Groq (strict mode) and OpenRouter
    # (the chosen model advertises it); set False for a backend without structured
    # outputs — then the prompt contract + Pydantic validation is the defense.
    llm_json_schema_response_format: bool = True

    # ---- Free-tier budget guard (verified 2026-12-26) ----
    # Groq free: 10 requests/min, 100 requests/day PER MODEL, enforced at the
    # organization level — "whichever threshold is hit first" (console.groq.com/
    # docs/rate-limits). OpenRouter :free: 20 requests/min and 50 requests/day at
    # under 10 credits purchased, a SHARED account-level pool across all :free
    # models (openrouter.ai/docs/api-reference/limits).
    llm_groq_daily_limit: int = 100
    llm_openrouter_daily_limit: int = 50
    # Stop sending to a provider for this long after this many consecutive 429s,
    # even if the day's budget is not spent — a limit hit per minute, not per day.
    llm_rate_limit_strikes: int = 3
    llm_circuit_open_minutes: int = 15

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
