"""
tests/test_procurement.py
============================
Exercises the minimal Procurement module (app/services/procurement.py)
against the real database, same db_session() pattern as
tests/omnichannel_billing/test_gst_invoice_compliance.py /
test_quotation_decimal.py.

Covers:
  - creating and fully receiving a PO atomically increases stock and
    creates an AP bill for the right amount.
  - a partial receipt updates quantity_received correctly, and a SECOND
    partial receipt against the same lines does not double-count (each
    receive call only ever adds the delta it was given, clamped against
    what's actually remaining on each line).
  - an APBill is created with the right amount and APVendor.outstanding_amount
    is incremented -- the exact thing this module exists to finally
    populate (see app/services/procurement.py's module docstring).
  - tenant isolation: a PO/vendor from one tenant is invisible to another.
"""
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select

from app.core.database import db_session
from app.crud import procurement as crud_procurement
from app.models.finance_phase2 import APBill, APVendor
from app.models.procurement import PurchaseOrder, PurchaseOrderLine, PurchaseOrderStatus
from app.models.tenants import Tenant
from app.models.universal_inventory import UniversalItemMaster
from app.models.universal_warehousing import UniversalStockBalance, UniversalStockTransaction, UniversalWarehouse
from app.schemas.procurement import PurchaseOrderCreate, PurchaseOrderLineCreate, PurchaseOrderReceiveRequest, ReceiveLineItem
from app.services import procurement as service

pytestmark = pytest.mark.asyncio


async def _make_tenant() -> uuid.UUID:
    async with db_session() as db:
        tenant = Tenant(name="Procurement Test", slug=f"procurement-{uuid.uuid4().hex[:10]}", plan="enterprise")
        db.add(tenant)
        await db.flush()
        await db.refresh(tenant)
        return tenant.id


async def _make_vendor(tenant_id: uuid.UUID) -> uuid.UUID:
    async with db_session() as db:
        vendor = APVendor(tenant_id=tenant_id, name=f"Vendor-{uuid.uuid4().hex[:6]}")
        db.add(vendor)
        await db.flush()
        await db.refresh(vendor)
        return vendor.id


async def _make_warehouse(tenant_id: uuid.UUID) -> uuid.UUID:
    async with db_session() as db:
        warehouse = UniversalWarehouse(tenant_id=tenant_id, name="Procurement Test WH", code=f"PROC-WH-{uuid.uuid4().hex[:8]}")
        db.add(warehouse)
        await db.flush()
        await db.refresh(warehouse)
        return warehouse.id


async def _make_item(tenant_id: uuid.UUID) -> uuid.UUID:
    async with db_session() as db:
        item = UniversalItemMaster(
            tenant_id=tenant_id, item_code=f"PROC-{uuid.uuid4().hex[:8]}",
            sku=f"PROC-SKU-{uuid.uuid4().hex[:8]}", name="Procurement Test Item",
        )
        db.add(item)
        await db.flush()
        await db.refresh(item)
        return item.id


async def _get_stock(tenant_id: uuid.UUID, item_id: uuid.UUID, warehouse_id: uuid.UUID) -> Decimal:
    async with db_session() as db:
        stmt = select(UniversalStockBalance.quantity_on_hand).where(
            UniversalStockBalance.tenant_id == tenant_id,
            UniversalStockBalance.item_id == item_id,
            UniversalStockBalance.warehouse_id == warehouse_id,
        )
        result = (await db.execute(stmt)).scalar_one_or_none()
        return Decimal(str(result)) if result is not None else Decimal("0")


async def _cleanup(*tenant_ids: uuid.UUID) -> None:
    async with db_session() as db:
        for tenant_id in tenant_ids:
            await db.execute(delete(UniversalStockTransaction).where(UniversalStockTransaction.tenant_id == tenant_id))
            await db.execute(delete(UniversalStockBalance).where(UniversalStockBalance.tenant_id == tenant_id))
            await db.execute(delete(APBill).where(APBill.tenant_id == tenant_id))
            await db.execute(delete(PurchaseOrderLine).where(PurchaseOrderLine.tenant_id == tenant_id))
            await db.execute(delete(PurchaseOrder).where(PurchaseOrder.tenant_id == tenant_id))
            await db.execute(delete(APVendor).where(APVendor.tenant_id == tenant_id))
            await db.execute(delete(UniversalItemMaster).where(UniversalItemMaster.tenant_id == tenant_id))
            await db.execute(delete(UniversalWarehouse).where(UniversalWarehouse.tenant_id == tenant_id))
            await db.execute(delete(Tenant).where(Tenant.id == tenant_id))


async def test_create_and_fully_receive_po_increases_stock_and_creates_ap_bill():
    tenant_id = await _make_tenant()
    vendor_id = await _make_vendor(tenant_id)
    warehouse_id = await _make_warehouse(tenant_id)
    item_id = await _make_item(tenant_id)
    try:
        async with db_session() as db:
            po = await service.create_purchase_order(
                db, tenant_id, None,
                PurchaseOrderCreate(
                    vendor_id=vendor_id, warehouse_id=warehouse_id,
                    lines=[PurchaseOrderLineCreate(item_id=item_id, quantity=10, unit_cost=Decimal("50.00"))],
                ),
            )
        assert po.status == PurchaseOrderStatus.DRAFT
        assert po.po_number.startswith("PO/")
        line_id = po.lines[0].id

        async with db_session() as db:
            result = await service.receive_purchase_order(
                db, tenant_id, None, po.id,
                PurchaseOrderReceiveRequest(lines=[ReceiveLineItem(line_id=line_id, quantity=10)]),
                idempotency_key=str(uuid.uuid4()),
            )

        assert result["purchase_order"]["status"] == "received"
        assert Decimal(result["ap_bill_amount"]) == Decimal("500.00")

        stock = await _get_stock(tenant_id, item_id, warehouse_id)
        assert stock == Decimal("10")

        async with db_session() as verify_db:
            bill = (await verify_db.execute(
                select(APBill).where(APBill.id == uuid.UUID(result["ap_bill_id"]))
            )).scalar_one()
            assert bill.amount == Decimal("500.00")
            assert bill.vendor_id == vendor_id

            vendor = (await verify_db.execute(select(APVendor).where(APVendor.id == vendor_id))).scalar_one()
            assert vendor.outstanding_amount == Decimal("500.00")

            po_row = (await verify_db.execute(select(PurchaseOrder).where(PurchaseOrder.id == po.id))).scalar_one()
            assert po_row.status == PurchaseOrderStatus.RECEIVED
    finally:
        await _cleanup(tenant_id)


async def test_partial_receipt_does_not_double_count_on_second_partial_receipt():
    tenant_id = await _make_tenant()
    vendor_id = await _make_vendor(tenant_id)
    warehouse_id = await _make_warehouse(tenant_id)
    item_id = await _make_item(tenant_id)
    try:
        async with db_session() as db:
            po = await service.create_purchase_order(
                db, tenant_id, None,
                PurchaseOrderCreate(
                    vendor_id=vendor_id, warehouse_id=warehouse_id,
                    lines=[PurchaseOrderLineCreate(item_id=item_id, quantity=100, unit_cost=Decimal("10.00"))],
                ),
            )
        line_id = po.lines[0].id

        # First partial receipt: 40 of 100.
        async with db_session() as db:
            first = await service.receive_purchase_order(
                db, tenant_id, None, po.id,
                PurchaseOrderReceiveRequest(lines=[ReceiveLineItem(line_id=line_id, quantity=40)]),
                idempotency_key=str(uuid.uuid4()),
            )
        assert first["purchase_order"]["status"] == "partially_received"
        assert first["purchase_order"]["lines"][0]["quantity_received"] == 40
        assert Decimal(first["ap_bill_amount"]) == Decimal("400.00")
        assert await _get_stock(tenant_id, item_id, warehouse_id) == Decimal("40")

        # Second partial receipt: another 30 of the remaining 60. Must
        # land on 70 total received, NOT 40+40=80 or any other double-
        # counted value, and must create a SEPARATE bill for only the
        # 30-unit delta (300.00), not re-bill the full 70 received so far.
        async with db_session() as db:
            second = await service.receive_purchase_order(
                db, tenant_id, None, po.id,
                PurchaseOrderReceiveRequest(lines=[ReceiveLineItem(line_id=line_id, quantity=30)]),
                idempotency_key=str(uuid.uuid4()),
            )
        assert second["purchase_order"]["status"] == "partially_received"
        assert second["purchase_order"]["lines"][0]["quantity_received"] == 70
        assert Decimal(second["ap_bill_amount"]) == Decimal("300.00")
        assert second["ap_bill_id"] != first["ap_bill_id"]
        assert await _get_stock(tenant_id, item_id, warehouse_id) == Decimal("70")

        # Vendor outstanding must be the SUM of both bills (400 + 300),
        # not overwritten or double-applied.
        async with db_session() as verify_db:
            vendor = (await verify_db.execute(select(APVendor).where(APVendor.id == vendor_id))).scalar_one()
            assert vendor.outstanding_amount == Decimal("700.00")

        # Attempting to receive more than the remaining 30 must be
        # rejected outright, not silently clamped.
        async with db_session() as db:
            with pytest.raises(HTTPException) as exc_info:
                await service.receive_purchase_order(
                    db, tenant_id, None, po.id,
                    PurchaseOrderReceiveRequest(lines=[ReceiveLineItem(line_id=line_id, quantity=31)]),
                    idempotency_key=str(uuid.uuid4()),
                )
        assert exc_info.value.status_code == 400
        # Confirmed nothing changed as a result of the rejected attempt.
        assert await _get_stock(tenant_id, item_id, warehouse_id) == Decimal("70")

        # Finish receiving the last 30 -- PO must now be fully RECEIVED.
        async with db_session() as db:
            third = await service.receive_purchase_order(
                db, tenant_id, None, po.id,
                PurchaseOrderReceiveRequest(lines=[ReceiveLineItem(line_id=line_id, quantity=30)]),
                idempotency_key=str(uuid.uuid4()),
            )
        assert third["purchase_order"]["status"] == "received"
        assert third["purchase_order"]["lines"][0]["quantity_received"] == 100
        assert await _get_stock(tenant_id, item_id, warehouse_id) == Decimal("100")
    finally:
        await _cleanup(tenant_id)


async def test_receive_is_tenant_isolated():
    tenant_a = await _make_tenant()
    tenant_b = await _make_tenant()
    vendor_a = await _make_vendor(tenant_a)
    warehouse_a = await _make_warehouse(tenant_a)
    item_a = await _make_item(tenant_a)
    try:
        async with db_session() as db:
            po = await service.create_purchase_order(
                db, tenant_a, None,
                PurchaseOrderCreate(
                    vendor_id=vendor_a, warehouse_id=warehouse_a,
                    lines=[PurchaseOrderLineCreate(item_id=item_a, quantity=5, unit_cost=Decimal("20.00"))],
                ),
            )

        # Tenant B must not be able to see or receive tenant A's PO.
        async with db_session() as db:
            not_found = await crud_procurement.get_purchase_order(db, tenant_b, po.id)
        assert not_found is None

        async with db_session() as db:
            with pytest.raises(HTTPException) as exc_info:
                await service.receive_purchase_order(
                    db, tenant_b, uuid.uuid4(), po.id,
                    PurchaseOrderReceiveRequest(lines=[ReceiveLineItem(line_id=po.lines[0].id, quantity=5)]),
                    idempotency_key=str(uuid.uuid4()),
                )
        assert exc_info.value.status_code == 404

        # Tenant A's stock/PO must be completely untouched by tenant B's
        # rejected attempt.
        assert await _get_stock(tenant_a, item_a, warehouse_a) == Decimal("0")
        async with db_session() as verify_db:
            po_row = (await verify_db.execute(select(PurchaseOrder).where(PurchaseOrder.id == po.id))).scalar_one()
            assert po_row.status == PurchaseOrderStatus.DRAFT

        # Tenant A's own vendor detail must never include tenant B's data
        # (there is none here, but this proves the query is tenant-scoped
        # rather than relying on there being nothing to leak).
        async with db_session() as db:
            with pytest.raises(HTTPException) as exc_info:
                await service.get_vendor_detail(db, tenant_b, vendor_a)
        assert exc_info.value.status_code == 404
    finally:
        await _cleanup(tenant_a, tenant_b)
