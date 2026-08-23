"""
AI-Native ERP — FastAPI Application Entry Point
=================================================
Multi-tenant asynchronous API server.

Startup order
-------------
  1. lifespan() fires → init_db() warms the asyncpg pool and Supabase client.
  2. Middleware stack is applied (CORS → TrustedHost → request-id logging).
  3. Routers are mounted under /api/v1.
  4. Health endpoints are available immediately at / and /health.

Usage
-----
    # Development (hot-reload)
    uvicorn main:app --reload --port 8000

    # Production (multi-worker)
    uvicorn main:app --host 0.0.0.0 --port 8000 --workers 4
"""

from __future__ import annotations

import sys
import time
import uuid
from contextlib import asynccontextmanager
from typing import Annotated, Any, AsyncGenerator

# structlog has no explicit structlog.configure() anywhere in this codebase
# -- every logger uses its default PrintLoggerFactory, which writes to
# sys.stdout using whatever encoding the process started with. On Windows,
# that's the console's codepage (cp1252), not UTF-8. Any log call whose
# message contains a character outside that codepage (e.g. an em-dash from
# an upstream error message) raises UnicodeEncodeError *from inside the
# logging call itself* -- including from global_exception_handler below,
# which turns "log the real error" into "crash while trying to log it,"
# discarding the real error and returning an opaque 500 with zero detail.
# Reconfiguring stdout/stderr to UTF-8 (replacing anything truly
# unencodable rather than raising) must happen before structlog's default
# logger is ever used -- as early as possible in this module.
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if sys.stderr.encoding and sys.stderr.encoding.lower() != "utf-8":
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import structlog
from fastapi import FastAPI, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

from app.core.config import settings
from app.core.database import check_db_health, close_db, init_db
from app.core.rate_limit import limiter
from app.core.storage_security import verify_order_capture_bucket_is_private

# ---------------------------------------------------------------------------
# Structured logging
# ---------------------------------------------------------------------------
log = structlog.get_logger(__name__)

# ---------------------------------------------------------------------------
# Sentry — must run before the FastAPI app below is constructed so the
# FastAPI integration can auto-instrument it. See app/core/sentry.py for
# why this was never actually being called despite being installed and
# configured (audit #14).
# ---------------------------------------------------------------------------
from app.core.sentry import init_sentry  # noqa: E402

init_sentry()


# ===========================================================================
# Response Schemas (Pydantic)
# ===========================================================================

class RootResponse(BaseModel):
    """Response body for the root GET / endpoint."""
    app: str = Field(..., description="Application name")
    version: str = Field(..., description="Semver version string")
    environment: str = Field(..., description="Runtime environment label")
    status: str = Field(..., description="Operational status")
    docs_url: str | None = Field(None, description="Interactive docs URL (None in production)")


class DatabaseHealthDetail(BaseModel):
    """Postgres-specific health metrics returned inside HealthResponse."""
    status: str
    latency_ms: float | None = None
    database: str | None = None
    postgres_version: str | None = None
    pool: dict[str, int] | None = None
    error: str | None = None


class HealthResponse(BaseModel):
    """
    Full health-check response body.

    Consumed by:
      • Kubernetes liveness / readiness probes  →  GET /health
      • Load-balancer health checks             →  GET /health
      • Deep diagnostic endpoint               →  GET /health/detailed
    """
    status: str = Field(..., description="'healthy' | 'degraded' | 'unhealthy'")
    environment: str
    version: str
    request_id: str
    uptime_seconds: float | None = None
    database: DatabaseHealthDetail | None = None


# ---------------------------------------------------------------------------
# Application start time (for uptime calculation)
# ---------------------------------------------------------------------------
_app_start: float = 0.0


# ===========================================================================
# Lifespan — startup / shutdown
# ===========================================================================

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """
    Manage database connections and background services for the app lifetime.

    Startup:
      • Warms the asyncpg connection pool with a probe query.
      • Creates the Supabase async client singleton.
      • Verifies the order-capture photo Storage bucket is private (logs
        CRITICAL, and refuses to start in production, if it isn't -- see
        app/core/storage_security.py and SECURITY_NOTES.md).
      • Records the application start timestamp.

    Shutdown:
      • Disposes the asyncpg pool (clean Postgres disconnects).
    """
    global _app_start
    _app_start = time.perf_counter()

    log.info(
        "app_startup",
        app=settings.APP_NAME,
        version=settings.APP_VERSION,
        env=settings.ENVIRONMENT,
    )

    if settings.ENVIRONMENT == "production" and settings.ENABLE_API_DOCS:
        log.warning(
            "api_docs_exposed_in_production",
            detail="ENABLE_API_DOCS=true — /api/docs, /api/redoc and /api/openapi.json are publicly served",
        )

    await init_db()
    await verify_order_capture_bucket_is_private()
    log.info("app_ready")

    yield  # ← application runs here

    log.info("app_shutdown")
    await close_db()


# ===========================================================================
# FastAPI Application
# ===========================================================================

# Interactive docs are off in production (security best practice) unless
# ENABLE_API_DOCS explicitly opts a deployment back in -- see that setting
# in app/core/config.py for why it's a separate flag rather than something
# you get by downgrading ENVIRONMENT.
DOCS_ENABLED: bool = settings.ENVIRONMENT != "production" or settings.ENABLE_API_DOCS

app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description=(
        "**AI-Native ERP** — multi-tenant REST API.\n\n"
        "All endpoints under `/api/v1` require a valid Supabase JWT "
        "(`Authorization: Bearer <token>`) unless documented otherwise."
    ),
    docs_url="/api/docs"        if DOCS_ENABLED else None,
    redoc_url="/api/redoc"      if DOCS_ENABLED else None,
    openapi_url="/api/openapi.json" if DOCS_ENABLED else None,
    lifespan=lifespan,
)

app.state.limiter = limiter
app.add_middleware(SlowAPIMiddleware)


# ===========================================================================
# Middleware Stack
# ===========================================================================

# 1. CORS — must be first so pre-flight OPTIONS requests are handled before
#    any business-logic middleware runs.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID"],
)

# 2. Trusted Host — rejects requests with unexpected Host headers.
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=settings.ALLOWED_HOSTS,
)

# 3. Tenant Authentication & Route Protection — validates X-Tenant-ID header
#    on every protected API request, binds tenant context to request.state,
#    and extends structlog contextvars for automatic per-request telemetry.
#    Must be registered after CORS / TrustedHost so those layers run first.
#    Health probes (/health, /), OpenAPI docs, and OPTIONS requests bypass this.
from app.middleware.tenant_auth import TenantAuthMiddleware  # noqa: E402

app.add_middleware(TenantAuthMiddleware)


# ===========================================================================
# Request Logging Middleware
# ===========================================================================

@app.middleware("http")
async def request_logging_middleware(request: Request, call_next) -> Response:
    """
    Attach a unique X-Request-ID to every request and log timing + status.

    The request_id propagates into structured log fields for every log call
    that happens within the same asyncio task, enabling distributed tracing
    without a dedicated tracer sidecar.
    """
    request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
    request.state.request_id = request_id

    t0 = time.perf_counter()

    with structlog.contextvars.bound_contextvars(
        request_id=request_id,
        method=request.method,
        path=request.url.path,
    ):
        log.info("request_received")
        response: Response = await call_next(request)
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)

        log.info(
            "request_completed",
            status_code=response.status_code,
            elapsed_ms=elapsed_ms,
        )

    response.headers["X-Request-ID"] = request_id
    return response


# ===========================================================================
# Global Exception Handlers
# ===========================================================================

from app.crud.crud_finance_core import FinanceCoreError


@app.exception_handler(FinanceCoreError)
async def finance_core_error_handler(request: Request, exc: FinanceCoreError) -> JSONResponse:
    """Translate finance-core CRUD domain errors into HTTP responses.

    Kept as a dedicated handler (rather than a try/except in every route)
    so crud_finance_core.py stays decoupled from FastAPI — it can raise
    FinanceCoreError from any caller, not just an HTTP request handler.
    """
    request_id = getattr(request.state, "request_id", "unknown")
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail, "request_id": request_id},
    )


@app.exception_handler(RateLimitExceeded)
async def rate_limit_exceeded_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    """Shared across every rate-limited route (login brute-force
    protection, AI chat, order-capture uploads — see
    app/core/rate_limit.py) — exc.detail is slowapi's own rendering of the
    specific limit that was hit (e.g. "20 per 1 minute"), so this handler
    doesn't need to know which endpoint/limit triggered it. Structured the
    same way as the app's other dict-detail error bodies (see
    order_capture.py's 413/415 responses)."""
    request_id = getattr(request.state, "request_id", "unknown")
    return JSONResponse(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        content={
            "detail": {
                "error": True,
                "type": "rate_limit_exceeded",
                "message": f"Rate limit exceeded ({exc.detail}). Please slow down and try again later.",
            },
            "request_id": request_id,
        },
    )


from app.services.ai.base import AIProviderError, AIProviderNotConfiguredError
from app.services.ai.usage import AIBudgetExceededError


@app.exception_handler(AIBudgetExceededError)
async def ai_budget_exceeded_handler(request: Request, exc: AIBudgetExceededError) -> JSONResponse:
    """A tenant's per-day AI spend cap (app/services/ai/usage.py:
    check_ai_budget) was already met before this call was attempted --
    fail closed with a clear, actionable message (429: this is a quota/
    rate-type rejection, not a server error), not a generic 500 that
    would hide *why* the AI call didn't go through."""
    request_id = getattr(request.state, "request_id", "unknown")
    return JSONResponse(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        content={
            "detail": {"error": True, "type": "ai_budget_exceeded", "message": str(exc)},
            "request_id": request_id,
        },
    )


@app.exception_handler(AIProviderError)
async def ai_provider_error_handler(request: Request, exc: AIProviderError) -> JSONResponse:
    """Registered after ai_budget_exceeded_handler above -- Starlette
    resolves exception handlers by walking the raised exception's MRO and
    using the first matching registration, so an AIBudgetExceededError
    (a subclass of AIProviderError) still hits the more specific handler
    above regardless of registration order; this one only ever catches a
    genuine provider failure (no API key, network error, malformed
    response -- see app/services/ai/base.py's no-silent-fallback
    contract) -- 503, not 500: the app itself is fine, an upstream AI
    provider is the thing that's unavailable."""
    request_id = getattr(request.state, "request_id", "unknown")
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    error_type = "ai_provider_not_configured" if isinstance(exc, AIProviderNotConfiguredError) else "ai_provider_error"
    return JSONResponse(
        status_code=status_code,
        content={
            "detail": {"error": True, "type": error_type, "message": str(exc)},
            "request_id": request_id,
        },
    )


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Catch-all for unhandled exceptions — returns a safe 500 response."""
    request_id = getattr(request.state, "request_id", "unknown")
    log.error(
        "unhandled_exception",
        request_id=request_id,
        path=request.url.path,
        error=str(exc),
        exc_info=True,
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "detail": "An internal server error occurred.",
            "request_id": request_id,
        },
    )


# ===========================================================================
# Root & Health Endpoints
# ===========================================================================

@app.get(
    "/",
    response_model=RootResponse,
    tags=["System"],
    summary="API root — confirms the service is reachable",
)
async def root() -> RootResponse:
    """
    Lightweight liveness check.
    Returns application identity metadata without touching the database.
    """
    return RootResponse(
        app=settings.APP_NAME,
        version=settings.APP_VERSION,
        environment=settings.ENVIRONMENT,
        status="operational",
        docs_url="/api/docs" if DOCS_ENABLED else None,
    )


@app.get(
    "/health",
    response_model=HealthResponse,
    tags=["System"],
    summary="Shallow health check — Kubernetes liveness probe",
)
async def health_check(request: Request) -> HealthResponse:
    """
    **Shallow health check** — does NOT probe the database.

    Use this endpoint for Kubernetes **liveness probes** where a fast
    response (< 5 ms) is needed. Returns 200 as long as the process is alive.
    """
    request_id = getattr(request.state, "request_id", str(uuid.uuid4()))
    uptime = round(time.perf_counter() - _app_start, 2) if _app_start else None

    return HealthResponse(
        status="healthy",
        environment=settings.ENVIRONMENT,
        version=settings.APP_VERSION,
        request_id=request_id,
        uptime_seconds=uptime,
    )


@app.get(
    "/health/detailed",
    response_model=HealthResponse,
    tags=["System"],
    summary="Deep health check — database connectivity + pool stats",
)
async def health_check_detailed(request: Request) -> HealthResponse:
    """
    **Deep health check** — probes the Postgres database and returns pool metrics.

    Use this endpoint for Kubernetes **readiness probes** (the pod should only
    receive traffic once the DB connection pool is ready) and for ops dashboards.

    Response fields:
    - `database.status` — `healthy` | `unhealthy`
    - `database.latency_ms` — round-trip time for `SELECT current_database()`
    - `database.pool` — asyncpg pool stats (size, checked_in, checked_out, overflow)
    """
    request_id = getattr(request.state, "request_id", str(uuid.uuid4()))
    uptime = round(time.perf_counter() - _app_start, 2) if _app_start else None

    db_health_raw: dict[str, Any] = await check_db_health()
    db_detail = DatabaseHealthDetail(**db_health_raw)

    overall_status = "healthy" if db_detail.status == "healthy" else "unhealthy"

    return JSONResponse(
        status_code=(
            status.HTTP_200_OK
            if overall_status == "healthy"
            else status.HTTP_503_SERVICE_UNAVAILABLE
        ),
        content=HealthResponse(
            status=overall_status,
            environment=settings.ENVIRONMENT,
            version=settings.APP_VERSION,
            request_id=request_id,
            uptime_seconds=uptime,
            database=db_detail,
        ).model_dump(),
    )


# ===========================================================================
# API v1 Router Registration
# ===========================================================================
# Uncomment each router as the corresponding module is created.
# All routers are mounted under /api/v1 with a consistent tag convention.
# ---------------------------------------------------------------------------

from app.api.v1.router import api_router

app.include_router(api_router, prefix="/api/v1")

# NOTE: The auth router is already mounted at /api/v1/auth via api_router
# (see app/api/v1/router.py: api_router.include_router(auth.router, prefix="/auth", ...)).
# A duplicate explicit mount used to exist here — removed to avoid two live
# copies of the same routes in the OpenAPI schema and app.routes.
