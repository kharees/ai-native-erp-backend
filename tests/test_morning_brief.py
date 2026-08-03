"""
tests/test_morning_brief.py
==============================
Regression coverage for app/services/morning_brief.py: every structured
fact (low-stock items, the top overdue invoice, a customer order-volume
spike, today's expected PO receipts) must come from real seeded rows,
independent of whatever the mocked AI provider returns. The AI is mocked
(no live API key in this environment -- same convention as
tests/test_universal_intelligence.py) and is asserted to have been given
those exact real facts; narrated_lines is asserted to be *exactly* the
mock's output, proving the service never fabricates or alters a number --
it only ever passes real facts to the model and returns the model's text
verbatim.

Seeding uses app.core.database.db_session() directly with real commits
(tests/test_analytics_tools.py's convention, not the db_session fixture's
uncommitted-transaction one) because get_morning_brief() calls handlers
in app/agent/tools/analytics_tools.py that open their own internal
db_session() -- a separate connection that would never see data seeded
only via an uncommitted fixture transaction.
"""
import json
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import delete

from app.core.database import db_session
from app.models.finance_phase2 import APVendor
from app.models.procurement import PurchaseOrder, PurchaseOrderStatus
from app.models.tenants import Tenant
from app.models.universal_customers import UniversalCustomer
from app.models.universal_inventory import UniversalItemMaster
from app.models.universal_invoices import UniversalTaxInvoice
from app.models.universal_warehousing import UniversalStockBalance, UniversalWarehouse
from app.services.morning_brief import clear_morning_brief_cache, get_morning_brief

pytestmark = pytest.mark.asyncio


def _mock_provider(narrated_lines: list[str]):
    provider = MagicMock()
    provider.complete = AsyncMock(return_value=json.dumps(narrated_lines))
    return provider


async def _make_tenant(name: str = "Morning Brief Test") -> uuid.UUID:
    async with db_session() as db:
        tenant = Tenant(name=name, slug=f"morning-brief-{uuid.uuid4().hex[:10]}", plan="enterprise")
        db.add(tenant)
        await db.flush()
        await db.refresh(tenant)
        return tenant.id


async def _make_customer(tenant_id: uuid.UUID, name: str) -> uuid.UUID:
    async with db_session() as db:
        customer = UniversalCustomer(tenant_id=tenant_id, name=name)
        db.add(customer)
        await db.flush()
        await db.refresh(customer)
        return customer.id


async def _make_item(tenant_id: uuid.UUID, name: str) -> uuid.UUID:
    async with db_session() as db:
        item = UniversalItemMaster(
            tenant_id=tenant_id, item_code=f"MB-{uuid.uuid4().hex[:8]}",
            sku=f"MB-SKU-{uuid.uuid4().hex[:8]}", name=name,
        )
        db.add(item)
        await db.flush()
        await db.refresh(item)
        return item.id


async def _make_warehouse(tenant_id: uuid.UUID) -> uuid.UUID:
    async with db_session() as db:
        warehouse = UniversalWarehouse(tenant_id=tenant_id, name="MB WH", code=f"MB-WH-{uuid.uuid4().hex[:8]}")
        db.add(warehouse)
        await db.flush()
        await db.refresh(warehouse)
        return warehouse.id


async def _make_stock(tenant_id: uuid.UUID, item_id: uuid.UUID, warehouse_id: uuid.UUID, available: float) -> None:
    async with db_session() as db:
        db.add(UniversalStockBalance(
            tenant_id=tenant_id, item_id=item_id, warehouse_id=warehouse_id,
            quantity_on_hand=Decimal(str(available)), quantity_reserved=Decimal("0"), quantity_allocated=Decimal("0"),
        ))
        await db.flush()


async def _make_invoice(tenant_id: uuid.UUID, customer_id: uuid.UUID, amount: float, days_ago: int) -> uuid.UUID:
    async with db_session() as db:
        invoice = UniversalTaxInvoice(
            tenant_id=tenant_id, customer_id=customer_id,
            invoice_number=f"MB-INV-{uuid.uuid4().hex[:8]}", status="ISSUED",
            total_amount=amount, subtotal=amount,
            created_at=datetime.now(timezone.utc) - timedelta(days=days_ago),
        )
        db.add(invoice)
        await db.flush()
        await db.refresh(invoice)
        return invoice.id


async def _make_vendor(tenant_id: uuid.UUID, name: str) -> uuid.UUID:
    async with db_session() as db:
        vendor = APVendor(tenant_id=tenant_id, name=name)
        db.add(vendor)
        await db.flush()
        await db.refresh(vendor)
        return vendor.id


async def _make_po_expected_today(tenant_id: uuid.UUID, vendor_id: uuid.UUID, warehouse_id: uuid.UUID, po_number: str) -> uuid.UUID:
    async with db_session() as db:
        po = PurchaseOrder(
            tenant_id=tenant_id, vendor_id=vendor_id, warehouse_id=warehouse_id,
            po_number=po_number, status=PurchaseOrderStatus.SENT,
            expected_date=datetime.now(timezone.utc),
        )
        db.add(po)
        await db.flush()
        await db.refresh(po)
        return po.id


async def _cleanup(tenant_id: uuid.UUID) -> None:
    async with db_session() as db:
        await db.execute(delete(PurchaseOrder).where(PurchaseOrder.tenant_id == tenant_id))
        await db.execute(delete(UniversalTaxInvoice).where(UniversalTaxInvoice.tenant_id == tenant_id))
        await db.execute(delete(UniversalStockBalance).where(UniversalStockBalance.tenant_id == tenant_id))
        await db.execute(delete(UniversalItemMaster).where(UniversalItemMaster.tenant_id == tenant_id))
        await db.execute(delete(UniversalWarehouse).where(UniversalWarehouse.tenant_id == tenant_id))
        await db.execute(delete(APVendor).where(APVendor.tenant_id == tenant_id))
        await db.execute(delete(UniversalCustomer).where(UniversalCustomer.tenant_id == tenant_id))
        await db.execute(delete(Tenant).where(Tenant.id == tenant_id))


async def test_morning_brief_reflects_real_data_and_never_fabricates_numbers():
    clear_morning_brief_cache()
    tenant_id = await _make_tenant()
    try:
        # --- Low stock: 4 items, only the ones <= threshold(10) qualify,
        # only the lowest 3 make the brief.
        warehouse_id = await _make_warehouse(tenant_id)
        item_critical = await _make_item(tenant_id, "Critical Widget")
        item_low_a = await _make_item(tenant_id, "Low Widget A")
        item_low_b = await _make_item(tenant_id, "Low Widget B")
        item_ok = await _make_item(tenant_id, "Well Stocked Widget")
        await _make_stock(tenant_id, item_critical, warehouse_id, available=1)   # <= 2 -> critical
        await _make_stock(tenant_id, item_low_a, warehouse_id, available=5)      # low, not critical
        await _make_stock(tenant_id, item_low_b, warehouse_id, available=8)      # low, not critical
        await _make_stock(tenant_id, item_ok, warehouse_id, available=50)        # excluded entirely

        # --- Overdue invoices: the older one must be picked even though
        # the newer one is a larger amount.
        customer_overdue = await _make_customer(tenant_id, "Overdue Customer")
        await _make_invoice(tenant_id, customer_overdue, amount=500.0, days_ago=95)   # most overdue
        await _make_invoice(tenant_id, customer_overdue, amount=50000.0, days_ago=2)  # larger, but recent

        # --- Customer order spike: 4 orders this week vs. 2 in the prior
        # 4-week window (weekly avg 0.5) -> ratio 8.0, qualifies.
        customer_spike = await _make_customer(tenant_id, "Spiking Customer")
        for _ in range(4):
            await _make_invoice(tenant_id, customer_spike, amount=10.0, days_ago=1)
        for _ in range(2):
            await _make_invoice(tenant_id, customer_spike, amount=10.0, days_ago=20)

        # --- Expected PO receipt today.
        vendor_id = await _make_vendor(tenant_id, "Reliable Vendor")
        po_id = await _make_po_expected_today(tenant_id, vendor_id, warehouse_id, "MB-PO-001")

        narrated = [
            "Critical Widget -- 1 unit available (critical).",
            "Low Widget A -- 5 units available.",
            "Low Widget B -- 8 units available.",
            "Overdue Customer's invoice is 95 days overdue for 500.0.",
            "Spiking Customer placed 4 orders this week, up from a 0.5/week average.",
            "MB-PO-001 from Reliable Vendor is expected today.",
        ]
        mock_provider = _mock_provider(narrated)
        with patch("app.services.morning_brief.get_ai_provider", return_value=mock_provider):
            brief = await get_morning_brief(tenant_id, use_cache=False)

        # Low stock: exactly the 3 lowest, in ascending order, real numbers.
        assert [i["item_name"] for i in brief["low_stock_items"]] == ["Critical Widget", "Low Widget A", "Low Widget B"]
        assert [i["available_quantity"] for i in brief["low_stock_items"]] == [1.0, 5.0, 8.0]

        # Top overdue invoice: the 95-days-old one, not the larger recent one.
        assert brief["top_overdue_invoice"]["customer_name"] == "Overdue Customer"
        assert brief["top_overdue_invoice"]["days_outstanding"] == 95
        assert brief["top_overdue_invoice"]["balance_due"] == 500.0

        # Customer spike: real computed counts/ratio.
        assert brief["customer_order_spike"]["customer_name"] == "Spiking Customer"
        assert brief["customer_order_spike"]["this_week_order_count"] == 4
        assert brief["customer_order_spike"]["trailing_4week_weekly_average"] == 0.5

        # Expected PO receipt: real seeded PO/vendor.
        assert len(brief["expected_po_receipts_today"]) == 1
        assert brief["expected_po_receipts_today"][0]["po_number"] == "MB-PO-001"
        assert brief["expected_po_receipts_today"][0]["vendor_name"] == "Reliable Vendor"
        assert brief["expected_po_receipts_today"][0]["purchase_order_id"] == str(po_id)

        # The AI's output is passed through verbatim -- exactly what the
        # mock returned, no alteration, no extra/missing lines.
        assert brief["narrated_lines"] == narrated

        # The AI was actually called, and given the real facts -- not a
        # generic/empty prompt. Spot-check real numbers/names made it in.
        mock_provider.complete.assert_called_once()
        prompt_text = str(mock_provider.complete.call_args)
        assert "Critical Widget" in prompt_text
        assert "Overdue Customer" in prompt_text
        assert "Spiking Customer" in prompt_text
        assert "Reliable Vendor" in prompt_text
        assert "500.0" in prompt_text
    finally:
        await _cleanup(tenant_id)


async def test_morning_brief_is_tenant_isolated():
    clear_morning_brief_cache()
    tenant_a = await _make_tenant("MB Tenant A")
    tenant_b = await _make_tenant("MB Tenant B")
    try:
        warehouse_a = await _make_warehouse(tenant_a)
        item_a = await _make_item(tenant_a, "Tenant A Item")
        await _make_stock(tenant_a, item_a, warehouse_a, available=1)

        warehouse_b = await _make_warehouse(tenant_b)
        item_b = await _make_item(tenant_b, "Tenant B Item")
        await _make_stock(tenant_b, item_b, warehouse_b, available=1)

        mock_provider = _mock_provider(["Tenant A Item -- 1 unit available (critical)."])
        with patch("app.services.morning_brief.get_ai_provider", return_value=mock_provider):
            brief_a = await get_morning_brief(tenant_a, use_cache=False)

        names = [i["item_name"] for i in brief_a["low_stock_items"]]
        assert "Tenant A Item" in names
        assert "Tenant B Item" not in names
    finally:
        await _cleanup(tenant_a)
        await _cleanup(tenant_b)


async def test_morning_brief_result_is_cached_per_tenant():
    clear_morning_brief_cache()
    tenant_id = await _make_tenant()
    try:
        warehouse_id = await _make_warehouse(tenant_id)
        item_id = await _make_item(tenant_id, "Cache Test Item")
        await _make_stock(tenant_id, item_id, warehouse_id, available=1)

        mock_provider = _mock_provider(["Cache Test Item -- 1 unit available (critical)."])
        with patch("app.services.morning_brief.get_ai_provider", return_value=mock_provider):
            first = await get_morning_brief(tenant_id, use_cache=True)
            second = await get_morning_brief(tenant_id, use_cache=True)

        # The AI provider was invoked once -- the second call was served
        # from cache, not recomputed.
        mock_provider.complete.assert_called_once()
        assert first == second
    finally:
        clear_morning_brief_cache()
        await _cleanup(tenant_id)
