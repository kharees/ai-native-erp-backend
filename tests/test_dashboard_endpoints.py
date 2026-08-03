"""
tests/test_dashboard_endpoints.py
====================================
Thin HTTP-level smoke tests for the 3 new dashboard endpoints -- proving
routing, RBAC wiring, and response shape end-to-end, complementary to the
detailed math/tenant-isolation coverage in tests/test_morning_brief.py and
tests/finance/test_cash_flow_daily.py (which call the underlying service
functions directly).
"""
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.asyncio


async def test_dashboard_stats_endpoint_returns_expected_shape(
    async_client: AsyncClient, auth_headers: dict, db_session: AsyncSession, setup_tenant
):
    res = await async_client.get("/api/v1/dashboard/stats", headers=auth_headers)
    assert res.status_code == 200, res.text
    data = res.json()
    assert set(data.keys()) == {"todays_sales", "cash_position", "pending_receivables", "low_stock"}
    assert data["todays_sales"]["value"] == 0
    assert data["todays_sales"]["change_pct_vs_yesterday"] is None
    assert data["cash_position"]["value"] == "0.00"
    assert data["pending_receivables"]["overdue_invoice_count"] == 0
    assert data["low_stock"]["sku_count"] == 0
    assert data["low_stock"]["critical_count"] == 0


async def test_dashboard_morning_brief_endpoint_empty_tenant(
    async_client: AsyncClient, auth_headers: dict, db_session: AsyncSession, setup_tenant
):
    # No low stock, no overdue invoices, no spike, no PO receipts seeded --
    # the AI provider must never even be called (see morning_brief.py's
    # `if facts:` guard), so this needs no AI mock at all.
    res = await async_client.get("/api/v1/dashboard/morning-brief", headers=auth_headers)
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["low_stock_items"] == []
    assert data["top_overdue_invoice"] is None
    assert data["customer_order_spike"] is None
    assert data["expected_po_receipts_today"] == []
    assert data["narrated_lines"] == []


async def test_cash_flow_daily_endpoint_returns_30_zero_filled_points(
    async_client: AsyncClient, auth_headers: dict, db_session: AsyncSession, setup_tenant
):
    res = await async_client.get("/api/v1/finance-reports/cash-flow-daily?days=30", headers=auth_headers)
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["days"] == 30
    assert len(data["points"]) == 30
    assert all(p["inflow"] == "0.00" and p["outflow"] == "0.00" for p in data["points"])
