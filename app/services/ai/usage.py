"""
app/services/ai/usage.py
==========================
Per-tenant AI spend tracking and budget enforcement.

Every real AI call in this codebase goes through one of the three
providers in this package (anthropic_provider.py, openai_provider.py,
gemini_provider.py). Each provider's complete()/complete_with_tools()
accepts an optional `usage_context: AIUsageContext` -- when a caller
supplies one:

  1. BEFORE calling the underlying SDK, check_ai_budget() sums that
     tenant's estimated_cost_usd for the current calendar day. If it's
     already >= settings.DAILY_AI_BUDGET_USD_PER_TENANT, the call is
     refused with AIBudgetExceededError -- fail closed, never a silent
     allow (a tenant operating just under a per-request rate limit could
     otherwise run up an unbounded bill; see the model docstring in
     app/models/ai_usage.py).
  2. AFTER a successful call, record_ai_usage() writes one AIUsageLog row
     using the token counts the provider's own response reported, and
     returns the estimated cost for that call.

A caller that omits usage_context gets neither check nor logging -- this
is intentionally opt-in at the provider boundary rather than mandatory,
so call sites that don't have tenant/db context yet (rare; see each
provider's call sites) don't hard-fail. Every real production call site
(app/agent/orchestrator/loop.py's run_turn, app/services/order_capture.py)
does pass one.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, time, timezone
from decimal import ROUND_HALF_UP, Decimal

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.ai_usage import AIUsageLog
from app.schemas.ai_usage import AIUsageByEndpoint, AIUsageSummary
from app.services.ai.base import AIProviderError, AIUsageContext

log = structlog.get_logger(__name__)


class AIBudgetExceededError(AIProviderError):
    """Raised by check_ai_budget when a tenant has already spent >= its
    daily AI budget. A subclass of AIProviderError so existing call sites
    that already catch AIProviderError (see base.py's no-silent-fallback
    contract) handle this the same way -- surfaced to the user, never
    swallowed."""


def estimate_cost_usd(provider: str, model: str, input_tokens: int, output_tokens: int) -> Decimal:
    """Looks up provider/model in settings.AI_MODEL_RATES_USD_PER_1M_TOKENS
    (falling back to that provider's "default" entry for an unlisted
    model, and to a $0 rate for an entirely unlisted provider -- this must
    never raise and block a call just because the rate table hasn't been
    updated yet for a brand-new model name)."""
    provider_rates = settings.AI_MODEL_RATES_USD_PER_1M_TOKENS.get(provider.lower(), {})
    rates = provider_rates.get(model) or provider_rates.get("default")
    if rates is None:
        log.warning("ai_usage.no_rate_found", provider=provider, model=model)
        return Decimal("0.00")

    input_cost = (Decimal(input_tokens) * Decimal(str(rates["input"]))) / Decimal("1000000")
    output_cost = (Decimal(output_tokens) * Decimal(str(rates["output"]))) / Decimal("1000000")
    return (input_cost + output_cost).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def _today_range_utc() -> tuple[datetime, datetime]:
    """Calendar-day boundary in UTC. The budget "resets the next day"
    requirement (see tests/test_ai_usage.py) means literally
    that: a fresh UTC calendar day, not a rolling 24h window -- simplest
    to reason about and to explain to a tenant asking "when does my
    budget reset"."""
    now = datetime.now(timezone.utc)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start.replace(hour=23, minute=59, second=59, microsecond=999999)
    return start, end


async def get_todays_spend_usd(db: AsyncSession, tenant_id: uuid.UUID) -> Decimal:
    start, end = _today_range_utc()
    stmt = select(func.coalesce(func.sum(AIUsageLog.estimated_cost_usd), 0)).where(
        AIUsageLog.tenant_id == tenant_id,
        AIUsageLog.created_at >= start,
        AIUsageLog.created_at <= end,
    )
    total = await db.scalar(stmt)
    return Decimal(str(total or "0.00"))


async def check_ai_budget(db: AsyncSession, tenant_id: uuid.UUID) -> None:
    """Raises AIBudgetExceededError if this tenant's spend so far today
    already meets or exceeds settings.DAILY_AI_BUDGET_USD_PER_TENANT.
    A budget of 0 or less disables the check (unlimited) -- see that
    setting's own docstring."""
    budget = Decimal(str(settings.DAILY_AI_BUDGET_USD_PER_TENANT))
    if budget <= 0:
        return

    spent = await get_todays_spend_usd(db, tenant_id)
    if spent >= budget:
        log.warning("ai_usage.budget_exceeded", tenant_id=str(tenant_id), spent=str(spent), budget=str(budget))
        raise AIBudgetExceededError(
            f"Daily AI budget of ${budget} exceeded for this tenant (already spent ${spent} today). "
            f"The budget resets at the start of the next UTC day."
        )


async def record_ai_usage(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID | None,
    endpoint: str,
    provider: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
) -> Decimal:
    """Writes one AIUsageLog row and returns its estimated cost. Uses
    flush(), not commit() -- same convention as every other write in this
    codebase's request-scoped session (see e.g. app/services/finance_reports.py
    callers); the enclosing request/transaction owns the commit boundary,
    not this helper."""
    cost = estimate_cost_usd(provider, model, input_tokens, output_tokens)
    db.add(AIUsageLog(
        tenant_id=tenant_id,
        user_id=user_id,
        endpoint=endpoint,
        provider=provider,
        model_name=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        estimated_cost_usd=cost,
    ))
    await db.flush()
    log.info(
        "ai_usage.recorded", tenant_id=str(tenant_id), endpoint=endpoint, provider=provider,
        model=model, input_tokens=input_tokens, output_tokens=output_tokens, cost_usd=str(cost),
    )
    return cost


async def get_usage_summary(
    db: AsyncSession, tenant_id: uuid.UUID, start_date: date, end_date: date,
) -> AIUsageSummary:
    """Aggregates AIUsageLog rows for one tenant over [start_date, end_date]
    (inclusive on both ends, in UTC calendar days) -- backs the admin/
    finance usage-summary endpoint. Grouped by endpoint so a tenant can see
    e.g. "agent_chat cost $12 of my $50 this month, order_capture cost $3."
    """
    range_start = datetime.combine(start_date, time.min, tzinfo=timezone.utc)
    range_end = datetime.combine(end_date, time.max, tzinfo=timezone.utc)

    by_endpoint_stmt = (
        select(
            AIUsageLog.endpoint,
            func.coalesce(func.sum(AIUsageLog.input_tokens), 0).label("input_tokens"),
            func.coalesce(func.sum(AIUsageLog.output_tokens), 0).label("output_tokens"),
            func.coalesce(func.sum(AIUsageLog.estimated_cost_usd), 0).label("cost"),
            func.count(AIUsageLog.id).label("call_count"),
        )
        .where(
            AIUsageLog.tenant_id == tenant_id,
            AIUsageLog.created_at >= range_start,
            AIUsageLog.created_at <= range_end,
        )
        .group_by(AIUsageLog.endpoint)
        .order_by(AIUsageLog.endpoint)
    )
    rows = (await db.execute(by_endpoint_stmt)).all()

    by_endpoint = [
        AIUsageByEndpoint(
            endpoint=row.endpoint,
            input_tokens=row.input_tokens,
            output_tokens=row.output_tokens,
            estimated_cost_usd=Decimal(str(row.cost)),
            call_count=row.call_count,
        )
        for row in rows
    ]

    return AIUsageSummary(
        tenant_id=tenant_id,
        start_date=start_date,
        end_date=end_date,
        total_input_tokens=sum(r.input_tokens for r in by_endpoint),
        total_output_tokens=sum(r.output_tokens for r in by_endpoint),
        total_estimated_cost_usd=sum((r.estimated_cost_usd for r in by_endpoint), Decimal("0.00")),
        total_calls=sum(r.call_count for r in by_endpoint),
        by_endpoint=by_endpoint,
    )
