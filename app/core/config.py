"""
app/core/config.py
==================
Centralised application settings loaded from environment variables via Pydantic-Settings.
All values are validated at startup — no silent misconfiguration.
"""

import json
from functools import lru_cache
from typing import List, Union

from pydantic import AnyHttpUrl, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # ------------------------------------------------------------------
    # Application
    # ------------------------------------------------------------------
    APP_NAME: str = "AI-Native ERP"
    APP_VERSION: str = "0.1.0"
    ENVIRONMENT: str = "development"  # development | staging | production
    DEBUG: bool = False
    # Serves /api/docs, /api/redoc and /api/openapi.json even when
    # ENVIRONMENT=production, where main.py otherwise disables all three.
    # Exists so a deployment that needs a browsable schema doesn't have to
    # downgrade ENVIRONMENT to do it -- that flag also gates the
    # fail-closed private-bucket check in app/core/storage_security.py and
    # DEBUG-level SQL echo, none of which should be weakened just to
    # publish docs. Off by default: an open schema advertises every route,
    # payload shape and error contract to anyone who finds the URL.
    ENABLE_API_DOCS: bool = False

    # ------------------------------------------------------------------
    # Security
    # ------------------------------------------------------------------
    SECRET_KEY: str
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30

    # ------------------------------------------------------------------
    # Supabase
    # ------------------------------------------------------------------
    SUPABASE_URL: str
    SUPABASE_ANON_KEY: str
    SUPABASE_SERVICE_ROLE_KEY: str

    # ------------------------------------------------------------------
    # Database (direct Postgres connection for SQLAlchemy async)
    # ------------------------------------------------------------------
    DATABASE_URL: str  # postgresql+asyncpg://user:pass@host:5432/db

    # ------------------------------------------------------------------
    # Connection Pool Tuning (asyncpg / SQLAlchemy)
    # ------------------------------------------------------------------
    DB_POOL_SIZE: int = 10        # persistent connections per worker process
    DB_MAX_OVERFLOW: int = 20     # extra burst connections beyond pool_size
    DB_POOL_TIMEOUT: int = 30     # seconds to wait for a free connection
    DB_POOL_RECYCLE: int = 1800   # seconds before a connection is recycled

    # ------------------------------------------------------------------
    # CORS / Hosts
    # ------------------------------------------------------------------
    # Annotated as Union[str, List[str]], not plain List[str] -- this is
    # deliberate, not a typo. pydantic-settings treats any list-typed field
    # as "complex" and tries to json.loads() the raw .env string for it
    # BEFORE any field_validator ever runs (see EnvSettingsSource.
    # prepare_field_value / decode_complex_value) -- a plain
    # comma-separated .env value like "http://a.com,http://b.com" is not
    # valid JSON, so that source-level decode raises SettingsError and the
    # process never even reaches parse_cors below, no matter what that
    # validator does. Once the annotation includes a non-complex member
    # (str) alongside the complex one (List[str]), pydantic-settings marks
    # the field "allow_parse_failure" -- a failed JSON decode is then
    # swallowed and the raw string is handed to parse_cors unchanged
    # instead. Confirmed empirically against this project's installed
    # pydantic-settings==2.3.0 (which predates the NoDecode annotation
    # added in later versions, the other supported way to opt a field out
    # of source-level JSON decoding). parse_cors' mode="before" validator
    # always returns a real list[str], so at runtime settings.CORS_ORIGINS
    # is always list[str] -- the str half of the annotation exists purely
    # to unlock this fallback path, never to be the field's actual type
    # once validation completes.
    CORS_ORIGINS: Union[str, List[str]] = ["http://localhost:3000"]
    # Same plain-comma-separated-string-in-.env failure mode as
    # CORS_ORIGINS above, same fix, same reason: .env has
    # "ALLOWED_HOSTS=localhost,127.0.0.1", not a JSON array.
    ALLOWED_HOSTS: Union[str, List[str]] = ["localhost", "127.0.0.1"]

    # ------------------------------------------------------------------
    # AI / LLM Keys
    # ------------------------------------------------------------------
    OPENAI_API_KEY: str = ""
    ANTHROPIC_API_KEY: str = ""
    GEMINI_API_KEY: str = ""
    AI_PROVIDER: str = "openai"  # "openai" | "anthropic" | "gemini" — which provider get_ai_provider() returns
    AI_MODEL_OPENAI: str = "gpt-4o-mini"
    AI_MODEL_ANTHROPIC: str = "claude-3-5-haiku-20241022"
    AI_MODEL_GEMINI: str = "gemini-flash-latest"
    # Vision-capable model for whichever provider AI_PROVIDER currently
    # selects -- pass to get_ai_provider(model=settings.AI_MODEL_VISION)
    # for a call that sends an image, instead of the default text model
    # above (AI_MODEL_OPENAI/ANTHROPIC/GEMINI aren't guaranteed vision-
    # capable, e.g. if pointed at a cheaper text-only model). A single
    # cross-provider setting can't validate itself against whichever
    # provider happens to be active -- if you switch AI_PROVIDER, update
    # this to a real model name for the new provider too (e.g.
    # "claude-3-5-sonnet-20241022" for anthropic, "gemini-flash-latest" for
    # gemini); each provider's own _model_supports_vision() denylist will
    # raise AIProviderError rather than silently sending images to a
    # mismatched model.
    AI_MODEL_VISION: str = "gpt-4o"

    # ------------------------------------------------------------------
    # AI usage / cost tracking (app/services/ai/usage.py)
    # ------------------------------------------------------------------
    # Per-tenant, per-calendar-day USD ceiling on estimated AI spend
    # (app/services/ai/usage.py:check_ai_budget, evaluated BEFORE every
    # provider call). A tenant that has already spent >= this much today
    # gets a fail-closed AIBudgetExceededError, not a silently-allowed
    # call -- see that module's docstring. 0 or negative disables the
    # check entirely (unlimited), for local dev / self-hosted deployments
    # that don't need it.
    DAILY_AI_BUDGET_USD_PER_TENANT: float = 5.0

    # $ per 1,000,000 tokens, input/output, per provider/model -- used by
    # app/services/ai/usage.py:estimate_cost_usd to turn the token counts
    # each provider's API response reports into an approximate USD figure.
    # These are list-price estimates (checked against each provider's
    # published pricing at the time this was written), not a live feed --
    # good enough to catch runaway spend, not a substitute for reconciling
    # against the provider's own billing console (see AIUsageLog's
    # docstring, app/models/ai_usage.py). Each provider has a "default"
    # entry used for any model name not explicitly listed (e.g. a new
    # model released after this table was last updated), rather than
    # raising and blocking every AI call until this table is edited.
    AI_MODEL_RATES_USD_PER_1M_TOKENS: dict = {
        "openai": {
            "gpt-4o-mini": {"input": 0.15, "output": 0.60},
            "gpt-4o": {"input": 2.50, "output": 10.00},
            "gpt-4-turbo": {"input": 10.00, "output": 30.00},
            "gpt-3.5-turbo": {"input": 0.50, "output": 1.50},
            "default": {"input": 2.50, "output": 10.00},
        },
        "anthropic": {
            "claude-3-5-haiku-20241022": {"input": 0.80, "output": 4.00},
            "claude-3-5-sonnet-20241022": {"input": 3.00, "output": 15.00},
            "claude-3-opus-20240229": {"input": 15.00, "output": 75.00},
            "default": {"input": 3.00, "output": 15.00},
        },
        "gemini": {
            "gemini-flash-latest": {"input": 0.075, "output": 0.30},
            "gemini-1.5-flash": {"input": 0.075, "output": 0.30},
            "gemini-1.5-pro": {"input": 1.25, "output": 5.00},
            "default": {"input": 0.075, "output": 0.30},
        },
    }

    # ------------------------------------------------------------------
    # Order Capture (app/services/order_capture.py)
    # ------------------------------------------------------------------
    # Lines whose fuzzy item-match score falls below this are flagged
    # needs_review=True rather than auto-accepted -- 0.0-1.0, compared
    # against match_confidence (itself thefuzz's token_sort_ratio / 100).
    CAPTURE_CONFIDENCE_THRESHOLD: float = 0.75
    # Supabase Storage bucket the uploaded order-photo bytes are written to
    # (via app.core.database.get_supabase(), the service-role client
    # already documented as the right tool for Storage operations). Must
    # be created in the real Supabase project's dashboard -- Alembic
    # migrations only manage Postgres schema, not Storage buckets.
    ORDER_CAPTURE_STORAGE_BUCKET: str = "order-captures"
    # Hard cap on an uploaded order-photo's size, enforced by
    # app/api/v1/endpoints/order_capture.py's upload_order_photo BEFORE
    # the body is fully read into memory (Content-Length pre-check, then
    # a chunked read that aborts as soon as this is exceeded) — default
    # 10 MB (10 * 1024 * 1024 bytes).
    MAX_UPLOAD_BYTES: int = 10485760

    # ------------------------------------------------------------------
    # Redis / Celery
    # ------------------------------------------------------------------
    REDIS_URL: str = "redis://localhost:6379/0"

    # ------------------------------------------------------------------
    # Sentry
    # ------------------------------------------------------------------
    SENTRY_DSN: str = ""

    @field_validator("CORS_ORIGINS", "ALLOWED_HOSTS", mode="before")
    @classmethod
    def parse_cors(cls, v):
        """Accepts either a JSON array string (e.g. '["a", "b"]') or a
        plain comma-separated string (e.g. 'a,b') for CORS_ORIGINS/
        ALLOWED_HOSTS in .env, so this class of startup error can't recur
        regardless of how .env happens to be edited -- see CORS_ORIGINS'
        own field comment for why a Union annotation is required for this
        validator to even be reached with the raw string in the first
        place."""
        if isinstance(v, str):
            if v.startswith("["):
                return json.loads(v)
            return [origin.strip() for origin in v.split(",") if origin.strip()]
        return v


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached singleton Settings instance."""
    return Settings()


settings = get_settings()
