from typing import List
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, desc

from app.models.finance_phase5 import AIFinanceInsight

# process_chat_query and scan_for_fraud_and_risks were removed from here
# entirely -- both were 100% hardcoded fabricated output (canned P&L/
# receivables/cash-flow text keyed off prompt keywords; two fake "detected"
# fraud incidents with invented dollar amounts), not real analysis, so
# there was no real logic to preserve. See app/agent/tools/finance_tools.py
# for the real, consolidated replacement (a get_finance_insights tool over
# this file's genuine get_insights query, narrated by the orchestrator's
# own model call instead of a keyword-matched canned-text generator).

class FinanceAICopilotService:

    async def get_insights(self, db: AsyncSession, tenant_id: UUID, skip: int = 0, limit: int = 50) -> List[AIFinanceInsight]:
        """Fetches the latest AI generated insights/alerts for the dashboard"""
        result = await db.execute(
            select(AIFinanceInsight)
            .where(AIFinanceInsight.tenant_id == tenant_id)
            .order_by(desc(AIFinanceInsight.created_at))
            .offset(skip).limit(limit)
        )
        return list(result.scalars().all())

finance_ai_service = FinanceAICopilotService()
