"""
app/api/v1/endpoints/dashboard.py
====================================
The main Dashboard's data endpoints: the 4-stat-card row and the Morning
Brief panel. Deliberately thin -- every number is produced by an existing,
real-SQL analytics tool or service (see app/agent/tools/analytics_tools.py,
app/services/finance_reports.py, app/services/morning_brief.py); this file
only calls them and reshapes their output for the two things the frontend
needs in as few round-trips as possible.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends

from app.agent.tools.analytics_tools import (
    handle_get_low_stock_items,
    handle_get_outstanding_dues,
    handle_get_sales_summary,
)
from app.core.database import get_db
from app.middleware.rbac import RequirePermission
from app.middleware.tenant_auth import TenantIDDep
from app.services.finance_reports import finance_reports_service
from app.services.morning_brief import (
    _CRITICAL_STOCK_THRESHOLD,
    _LOW_STOCK_THRESHOLD,
    get_morning_brief,
)
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()

_OVERDUE_AGING_BUCKETS = {"31-60", "61-90", "90+"}


def _pct_change(today_value: float, yesterday_value: float) -> float | None:
    """None (not 0 or a fabricated number) when yesterday had no sales at
    all -- a percentage change against a zero base is undefined, not 0%."""
    if yesterday_value == 0:
        return None
    return round(((today_value - yesterday_value) / yesterday_value) * 100, 2)


@router.get("/stats", dependencies=[Depends(RequirePermission("Finance", "Reports", "Read"))])
async def get_dashboard_stats(tenant_id: TenantIDDep, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    today = date.today()
    yesterday = today - timedelta(days=1)

    todays_sales = await handle_get_sales_summary(tenant_id=tenant_id, date_from=today, date_to=today)
    yesterdays_sales = await handle_get_sales_summary(tenant_id=tenant_id, date_from=yesterday, date_to=yesterday)

    dashboard_summary = await finance_reports_service.generate_dashboard_summary(db, tenant_id, today)

    outstanding = await handle_get_outstanding_dues(tenant_id=tenant_id)
    overdue_count = sum(
        1 for inv in outstanding["invoices"] if inv["aging_bucket"] in _OVERDUE_AGING_BUCKETS
    )

    low_stock = await handle_get_low_stock_items(tenant_id=tenant_id, threshold=_LOW_STOCK_THRESHOLD)
    critical_count = sum(
        1 for item in low_stock["items"] if item["available_quantity"] <= _CRITICAL_STOCK_THRESHOLD
    )

    return {
        "todays_sales": {
            "value": todays_sales["total_sales_value"],
            "invoice_count": todays_sales["invoice_count"],
            "change_pct_vs_yesterday": _pct_change(
                todays_sales["total_sales_value"], yesterdays_sales["total_sales_value"]
            ),
        },
        "cash_position": {
            "value": dashboard_summary.cashPosition,
        },
        "pending_receivables": {
            "value": outstanding["total_outstanding"],
            "overdue_invoice_count": overdue_count,
        },
        "low_stock": {
            "sku_count": len(low_stock["items"]),
            "critical_count": critical_count,
        },
    }


@router.get("/morning-brief", dependencies=[Depends(RequirePermission("Finance", "Reports", "Read"))])
async def get_dashboard_morning_brief(tenant_id: TenantIDDep) -> dict[str, Any]:
    return await get_morning_brief(tenant_id)
