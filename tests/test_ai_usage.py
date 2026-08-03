"""
tests/test_ai_usage.py
=========================
Covers app/services/ai/usage.py's per-tenant AI spend tracking and daily
budget enforcement -- there was previously no token/cost tracking
anywhere in this codebase; a tenant operating just under the existing
per-request rate limits could otherwise run up a large, invisible LLM
bill.

  - usage is logged after a real provider call (mocked SDK, same
    boundary tests/test_ai_provider.py already draws).
  - the budget check blocks once a tenant's spend today reaches/exceeds
    settings.DAILY_AI_BUDGET_USD_PER_TENANT.
  - the budget resets on a new UTC calendar day (yesterday's spend
    doesn't count against today).
  - usage rows -- and therefore both the budget check and the summary
    endpoint's aggregates -- are tenant-isolated.
"""
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import delete, select

from app.core.config import settings
from app.core.database import db_session
from app.models.ai_usage import AIUsageLog
from app.models.tenants import Tenant
from app.services.ai.anthropic_provider import AnthropicProvider
from app.services.ai.base import AIUsageContext
from app.services.ai.usage import (
    AIBudgetExceededError,
    check_ai_budget,
    estimate_cost_usd,
    get_todays_spend_usd,
    get_usage_summary,
    record_ai_usage,
)

pytestmark = pytest.mark.asyncio


async def _make_tenant() -> uuid.UUID:
    async with db_session() as db:
        tenant = Tenant(name="AI Usage Test", slug=f"ai-usage-{uuid.uuid4().hex[:10]}", plan="enterprise")
        db.add(tenant)
        await db.flush()
        await db.refresh(tenant)
        return tenant.id


async def _cleanup(*tenant_ids: uuid.UUID) -> None:
    async with db_session() as db:
        for tenant_id in tenant_ids:
            await db.execute(delete(AIUsageLog).where(AIUsageLog.tenant_id == tenant_id))
            await db.execute(delete(Tenant).where(Tenant.id == tenant_id))


async def test_usage_is_logged_after_a_chat_call():
    """A real AnthropicProvider.complete() call (mocked SDK client, same
    boundary as tests/test_ai_provider.py) with a usage_context must write
    one AIUsageLog row using the token counts the (mocked) response
    reported, and the cost must match estimate_cost_usd's own table-driven
    calculation -- not a hardcoded/guessed number."""
    tenant_id = await _make_tenant()
    try:
        provider = AnthropicProvider(api_key="test-key", model="claude-3-5-haiku-20241022")
        text_block = MagicMock(type="text", text="hello")
        mock_usage = MagicMock(input_tokens=1000, output_tokens=500)
        mock_response = MagicMock(content=[text_block], usage=mock_usage)
        provider._client.messages.create = AsyncMock(return_value=mock_response)

        async with db_session() as db:
            usage_context = AIUsageContext(db=db, tenant_id=tenant_id, endpoint="agent_chat", user_id=None)
            result = await provider.complete([{"role": "user", "content": "hi"}], usage_context=usage_context)

        assert result == "hello"

        async with db_session() as verify_db:
            row = (await verify_db.execute(
                select(AIUsageLog).where(AIUsageLog.tenant_id == tenant_id)
            )).scalar_one()

        assert row.endpoint == "agent_chat"
        assert row.provider == "anthropic"
        assert row.model_name == "claude-3-5-haiku-20241022"
        assert row.input_tokens == 1000
        assert row.output_tokens == 500
        expected_cost = estimate_cost_usd("anthropic", "claude-3-5-haiku-20241022", 1000, 500)
        assert row.estimated_cost_usd == expected_cost
        assert expected_cost > Decimal("0.00")  # sanity: the rate table actually has a real entry for this model
    finally:
        await _cleanup(tenant_id)


async def test_budget_check_blocks_once_threshold_crossed(monkeypatch):
    tenant_id = await _make_tenant()
    try:
        monkeypatch.setattr(settings, "DAILY_AI_BUDGET_USD_PER_TENANT", 1.0)

        async with db_session() as db:
            # Under budget: two calls that together are still < $1.00.
            await record_ai_usage(
                db, tenant_id=tenant_id, user_id=None, endpoint="agent_chat",
                provider="anthropic", model="claude-3-5-haiku-20241022",
                input_tokens=100_000, output_tokens=50_000,  # ~$0.28
            )
        async with db_session() as db:
            await check_ai_budget(db, tenant_id)  # must not raise yet

        async with db_session() as db:
            # Push spend over the $1.00 budget.
            await record_ai_usage(
                db, tenant_id=tenant_id, user_id=None, endpoint="agent_chat",
                provider="anthropic", model="claude-3-5-haiku-20241022",
                input_tokens=500_000, output_tokens=200_000,  # ~$1.20 more
            )

        async with db_session() as db:
            spent = await get_todays_spend_usd(db, tenant_id)
            assert spent >= Decimal("1.0")

            with pytest.raises(AIBudgetExceededError):
                await check_ai_budget(db, tenant_id)

        # The provider itself must refuse the call BEFORE touching the SDK
        # (fail closed) -- not just the standalone check_ai_budget helper.
        provider = AnthropicProvider(api_key="test-key", model="claude-3-5-haiku-20241022")
        provider._client.messages.create = AsyncMock(side_effect=AssertionError("SDK must not be called over budget"))
        async with db_session() as db:
            usage_context = AIUsageContext(db=db, tenant_id=tenant_id, endpoint="agent_chat", user_id=None)
            with pytest.raises(AIBudgetExceededError):
                await provider.complete([{"role": "user", "content": "hi"}], usage_context=usage_context)
    finally:
        await _cleanup(tenant_id)


async def test_budget_resets_the_next_day(monkeypatch):
    tenant_id = await _make_tenant()
    try:
        monkeypatch.setattr(settings, "DAILY_AI_BUDGET_USD_PER_TENANT", 1.0)

        yesterday = datetime.now(timezone.utc) - timedelta(days=1)
        async with db_session() as db:
            db.add(AIUsageLog(
                tenant_id=tenant_id, user_id=None, endpoint="agent_chat", provider="anthropic",
                model_name="claude-3-5-haiku-20241022", input_tokens=1_000_000, output_tokens=500_000,
                estimated_cost_usd=Decimal("5.00"),  # well over today's $1 budget, but dated yesterday
                created_at=yesterday,
            ))

        async with db_session() as db:
            spent_today = await get_todays_spend_usd(db, tenant_id)
            assert spent_today == Decimal("0.00")
            await check_ai_budget(db, tenant_id)  # must not raise -- yesterday's spend doesn't carry over
    finally:
        await _cleanup(tenant_id)


async def test_usage_rows_and_budget_are_tenant_isolated(monkeypatch):
    tenant_a = await _make_tenant()
    tenant_b = await _make_tenant()
    try:
        monkeypatch.setattr(settings, "DAILY_AI_BUDGET_USD_PER_TENANT", 1.0)

        async with db_session() as db:
            # Tenant A spends well over its budget.
            await record_ai_usage(
                db, tenant_id=tenant_a, user_id=None, endpoint="agent_chat",
                provider="anthropic", model="claude-3-5-haiku-20241022",
                input_tokens=1_000_000, output_tokens=500_000,
            )

        async with db_session() as db:
            with pytest.raises(AIBudgetExceededError):
                await check_ai_budget(db, tenant_a)
            # Tenant B has spent nothing -- must not see tenant A's usage.
            await check_ai_budget(db, tenant_b)
            assert await get_todays_spend_usd(db, tenant_b) == Decimal("0.00")

        async with db_session() as db:
            today = datetime.now(timezone.utc).date()
            summary_a = await get_usage_summary(db, tenant_a, today, today)
            summary_b = await get_usage_summary(db, tenant_b, today, today)

        assert summary_a.total_calls == 1
        assert summary_b.total_calls == 0
        assert summary_b.total_estimated_cost_usd == Decimal("0.00")
    finally:
        await _cleanup(tenant_a, tenant_b)
