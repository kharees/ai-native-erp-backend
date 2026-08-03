"""
app/api/v1/endpoints/ai_usage.py
===================================
Admin/finance-gated view of a tenant's AI usage and estimated spend.
Scoped to the caller's own tenant (get_verified_tenant_id), same pattern
as every other finance reporting endpoint (app/api/v1/endpoints/
finance_reports.py) -- there is no cross-tenant "view any tenant's usage"
concept anywhere else in this codebase, so this doesn't introduce one.
"""
from datetime import date, timedelta

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.middleware.tenant_auth import get_verified_tenant_id
from app.middleware.rbac import RequirePermission
from app.schemas.ai_usage import AIUsageSummary
from app.services.ai.usage import get_usage_summary

router = APIRouter()


@router.get(
    "/usage-summary",
    response_model=AIUsageSummary,
    dependencies=[Depends(RequirePermission("Finance", "AIUsage", "Read"))],
)
async def get_ai_usage_summary(
    request: Request,
    start_date: date | None = None,
    end_date: date | None = None,
    db: AsyncSession = Depends(get_db),
):
    """Aggregated AI token usage + estimated USD cost for the caller's
    tenant over [start_date, end_date], grouped by endpoint (e.g.
    "agent_chat", "order_capture"). Defaults to the last 30 days
    (inclusive) when no range is given."""
    tenant_id = await get_verified_tenant_id(request)
    if end_date is None:
        end_date = date.today()
    if start_date is None:
        start_date = end_date - timedelta(days=29)
    return await get_usage_summary(db, tenant_id, start_date, end_date)
