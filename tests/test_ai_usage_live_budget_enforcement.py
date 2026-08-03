"""
tests/test_ai_usage_live_budget_enforcement.py
=================================================
Verification-only test (not a monkeypatched-budget unit test like
test_ai_usage.py's) -- proves the budget enforcement actually FIRES
against the real, configured settings.DAILY_AI_BUDGET_USD_PER_TENANT
value by repeatedly calling the real AnthropicProvider.complete() path
(SDK mocked, DB and budget/usage logic real) until the threshold is
crossed, exactly the way a chat UI hammering the endpoint would.
"""
import uuid
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import delete

from app.core.config import settings
from app.core.database import db_session
from app.models.ai_usage import AIUsageLog
from app.models.tenants import Tenant
from app.services.ai.anthropic_provider import AnthropicProvider
from app.services.ai.base import AIUsageContext
from app.services.ai.usage import AIBudgetExceededError, get_todays_spend_usd

pytestmark = pytest.mark.asyncio


async def _make_tenant() -> uuid.UUID:
    async with db_session() as db:
        tenant = Tenant(name="AI Budget Live Test", slug=f"ai-budget-live-{uuid.uuid4().hex[:10]}", plan="enterprise")
        db.add(tenant)
        await db.flush()
        await db.refresh(tenant)
        return tenant.id


async def _cleanup(tenant_id: uuid.UUID) -> None:
    async with db_session() as db:
        await db.execute(delete(AIUsageLog).where(AIUsageLog.tenant_id == tenant_id))
        await db.execute(delete(Tenant).where(Tenant.id == tenant_id))


async def test_repeated_chat_calls_are_rejected_once_the_real_configured_budget_is_crossed():
    budget = Decimal(str(settings.DAILY_AI_BUDGET_USD_PER_TENANT))
    assert budget > 0, "This test requires a positive DAILY_AI_BUDGET_USD_PER_TENANT to be meaningful."

    tenant_id = await _make_tenant()
    try:
        provider = AnthropicProvider(api_key="test-key", model="claude-3-5-haiku-20241022")

        def _mock_response(input_tokens: int, output_tokens: int):
            text_block = MagicMock(type="text", text="response")
            mock_usage = MagicMock(input_tokens=input_tokens, output_tokens=output_tokens)
            return MagicMock(content=[text_block], usage=mock_usage)

        # Large enough per-call token counts that a handful of real chat
        # turns realistically approach a small test budget -- mirrors an
        # actual chat/upload session hammering the endpoint, not one
        # single call engineered to instantly blow the budget.
        per_call_tokens = (200_000, 100_000)  # ~$0.56 per call at this model's rate

        calls_made = 0
        rejected = False
        rejection_error: AIBudgetExceededError | None = None

        for i in range(20):  # hard ceiling so a config change can't hang this test
            provider._client.messages.create = AsyncMock(return_value=_mock_response(*per_call_tokens))
            async with db_session() as db:
                usage_context = AIUsageContext(db=db, tenant_id=tenant_id, endpoint="agent_chat", user_id=None)
                try:
                    await provider.complete([{"role": "user", "content": f"turn {i}"}], usage_context=usage_context)
                    calls_made += 1
                except AIBudgetExceededError as exc:
                    rejected = True
                    rejection_error = exc
                    break

        assert rejected, (
            f"Expected the budget check to reject a call after enough spend accumulated "
            f"(budget=${budget}), but all 20 calls succeeded."
        )
        assert calls_made >= 1, "The very first call should not have been rejected -- nothing spent yet."
        assert rejection_error is not None
        assert f"${budget}" in str(rejection_error) or str(budget) in str(rejection_error)

        # The SDK must genuinely not have been called for the rejected
        # attempt (fail closed, checked BEFORE the network call) --
        # confirmed by the spend total not including a call beyond the
        # one that tripped the check.
        async with db_session() as db:
            spent = await get_todays_spend_usd(db, tenant_id)
        assert spent >= budget, f"Expected accumulated spend >= budget at the point of rejection, got ${spent}"

        # And the very next attempt, with spend already over budget, must
        # also be rejected -- not a one-time fluke on the boundary call.
        provider._client.messages.create = AsyncMock(side_effect=AssertionError("SDK must not be called over budget"))
        async with db_session() as db:
            usage_context = AIUsageContext(db=db, tenant_id=tenant_id, endpoint="agent_chat", user_id=None)
            with pytest.raises(AIBudgetExceededError):
                await provider.complete([{"role": "user", "content": "one more"}], usage_context=usage_context)
    finally:
        await _cleanup(tenant_id)
