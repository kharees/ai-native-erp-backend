"""
tests/finance/test_phase5_ai.py
==================================
POST /finance-ai/chat and POST /finance-ai/scan-fraud were removed --
both backed 100% hardcoded fabricated output (a canned "Net Profit margin
is currently healthy at 28%" keyed off the word "p&l" in the prompt; two
fake "detected" fraud incidents with invented dollar amounts), not real
analysis -- see app/services/finance_ai_copilot.py's module comment. The
real replacement is a get_finance_insights tool in app/agent/tools/
finance_tools.py (tests/test_agent_tools_consolidation.py), narrated by
the orchestrator's own model call instead of a keyword-matched generator.

GET /finance-ai/insights was always real (a genuine query against
AIFinanceInsight) and is kept -- this test now seeds a real insight
directly instead of relying on the removed fake scan-fraud endpoint to
populate one.
"""
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.finance_phase5 import AIFinanceInsight


@pytest.mark.asyncio
async def test_list_insights_returns_real_seeded_data(async_client: AsyncClient, setup_tenant, auth_headers, db_session: AsyncSession):
    insight = AIFinanceInsight(
        tenant_id=setup_tenant.id,
        insight_type="FRAUD_RISK",
        title="Test Insight",
        description="A real, directly-seeded insight row.",
        severity="HIGH",
        confidence_score=90.0,
        status="PENDING",
    )
    db_session.add(insight)
    await db_session.flush()

    resp = await async_client.get("/api/v1/finance-ai/insights", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()
    assert any(i["title"] == "Test Insight" and i["tenant_id"] == str(setup_tenant.id) for i in data)
