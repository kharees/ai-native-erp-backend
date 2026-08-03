"""
app/services/procurement.py
==============================
Minimal Procurement module: create a Purchase Order, receive it (in full
or in part, possibly across several calls), and feed the existing AP
accounting layer (app/models/finance_phase2.py's APVendor/APBill) with a
real bill for what was actually received -- instead of AP outstanding
balances only ever being set by hand, which is the state this codebase
was in before this module existed.

Deliberately lean, matching the spec this was built against: no approval
workflow, no RFQ/vendor-quote comparison, no multi-level hierarchy.
create_purchase_order -> receive_purchase_order (n times, until fully
received) is the entire lifecycle.

Concurrency + idempotency
--------------------------
receive_purchase_order follows the exact same idempotency-key pattern as
app/services/sales_fulfillment.py's create_invoice_with_stock_deduction:
claim_idempotency_key first (its own committed transaction, so a
concurrent retry with the same key gets rejected via a real unique-
constraint conflict, not a race), then one atomic `db.begin()` block for
the whole receive (line-quantity updates + stock movements + PO status +
AP bill), which commits or rolls back together, wrapped in try/except so
a failure after the claim releases it instead of permanently 409ing
every legitimate retry. See that module's own docstring for the full
rationale -- not repeated here.

Within that transaction, two levels of row-locking prevent double-
counting on quantity_received under real concurrency (two overlapping
receive calls against the same PO, e.g. a retried request racing the
original): the PO header row (status field) and every one of its line
rows (quantity_received) are SELECT ... FOR UPDATE'd before any read that
decides how much more can be received -- see crud/procurement.py's
get_purchase_order_header_locked / get_purchase_order_lines_locked.

Each receive call creates exactly one APBill for the value received in
THAT call (not the PO's total value) -- a second partial receipt creates
a second, separate bill for the additional value. This is both the
correct real-world modeling (a partial shipment usually arrives with its
own vendor invoice) and what keeps quantity_received/outstanding_amount
from ever double-counting: nothing here ever re-derives "total received
so far" and re-bills it, each call only bills the delta it was actually
given.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.crud import procurement as crud_procurement
from app.crud import universal_numbering as crud_numbering
from app.crud import universal_warehousing as crud_warehousing
from app.models.finance_phase2 import APBill, APVendor
from app.models.procurement import PurchaseOrder, PurchaseOrderStatus
from app.schemas.procurement import PurchaseOrderCreate, PurchaseOrderReceiveRequest
from app.schemas.universal_warehousing import StockMovementRequest
from app.services.gst_compliance import get_current_financial_year
from app.services.idempotency import claim_idempotency_key, complete_idempotency_key, release_idempotency_key
from app.services.outbox import enqueue_event

_PO_ENTITY_TYPE = "purchase_order"
_AP_BILL_ENTITY_TYPE = "ap_bill"
_RECEIVE_ENDPOINT = "procurement.receive_purchase_order"

# No payment-terms field exists anywhere in this lean scope (vendor,
# tenant, or PO) to derive a due date from -- a flat 30-day default is a
# reasonable placeholder or (see APBill.due_date, non-nullable) since
# something must be written; a future payment-terms feature would
# override this, not this module.
_DEFAULT_BILL_DUE_DAYS = 30


async def create_purchase_order(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID | None, payload: PurchaseOrderCreate,
) -> PurchaseOrder:
    """Creates the PO in DRAFT status. Does not touch stock or AP at all
    -- see receive_purchase_order for the only thing that does."""
    po_number = await crud_numbering.generate_next_number(
        db, tenant_id, _PO_ENTITY_TYPE, financial_year=get_current_financial_year(),
    )
    po = await crud_procurement.create_purchase_order(
        db, tenant_id,
        vendor_id=payload.vendor_id,
        warehouse_id=payload.warehouse_id,
        po_number=po_number,
        expected_date=payload.expected_date,
        created_by=user_id,
        lines=[line.model_dump() for line in payload.lines],
    )
    await db.flush()
    return po


async def receive_purchase_order(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID | None,
    po_id: uuid.UUID,
    payload: PurchaseOrderReceiveRequest,
    idempotency_key: str | None,
) -> dict[str, Any]:
    claim = await claim_idempotency_key(db, tenant_id, _RECEIVE_ENDPOINT, idempotency_key)
    if claim.replay_response is not None:
        return claim.replay_response
    if claim.conflict:
        raise HTTPException(
            status_code=409,
            detail="A receive request with this idempotency key is already being processed.",
        )

    try:
        async with db.begin():
            po = await crud_procurement.get_purchase_order_header_locked(db, tenant_id, po_id)
            if po is None:
                raise HTTPException(status_code=404, detail=f"Purchase order '{po_id}' not found.")
            if po.status in (PurchaseOrderStatus.RECEIVED, PurchaseOrderStatus.CANCELLED):
                raise HTTPException(
                    status_code=400,
                    detail=f"Purchase order is already '{po.status.value}' and cannot receive more stock.",
                )

            lines = await crud_procurement.get_purchase_order_lines_locked(db, tenant_id, po_id)
            lines_by_id = {line.id: line for line in lines}

            received_value = Decimal("0.00")
            for entry in payload.lines:
                line = lines_by_id.get(entry.line_id)
                if line is None:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Line '{entry.line_id}' does not belong to purchase order '{po_id}'.",
                    )
                remaining = Decimal(str(line.quantity)) - Decimal(str(line.quantity_received))
                receiving_now = Decimal(str(entry.quantity))
                if receiving_now > remaining:
                    raise HTTPException(
                        status_code=400,
                        detail=(
                            f"Line '{entry.line_id}': cannot receive {entry.quantity}, only "
                            f"{remaining} remains unreceived on this line."
                        ),
                    )

                line.quantity_received = Decimal(str(line.quantity_received)) + receiving_now
                received_value += receiving_now * line.unit_cost

                movement = StockMovementRequest(
                    item_id=line.item_id,
                    warehouse_id=po.warehouse_id,
                    transaction_type="IN",
                    reference_type="purchase_order",
                    reference_id=str(po.id),
                    quantity=entry.quantity,
                    metadata={"unit_cost": float(line.unit_cost)},
                )
                await crud_warehousing.execute_stock_movement(db, tenant_id, user_id, movement)

            # Status derived from the FULL line set (not just the lines
            # touched this call) -- a partial receipt naming only some
            # lines must still correctly reflect the other, untouched
            # lines' state.
            fully_received = all(
                Decimal(str(l.quantity_received)) >= Decimal(str(l.quantity)) for l in lines
            )
            any_received = any(Decimal(str(l.quantity_received)) > 0 for l in lines)
            po.status = (
                PurchaseOrderStatus.RECEIVED if fully_received
                else PurchaseOrderStatus.PARTIALLY_RECEIVED if any_received
                else po.status
            )

            vendor = (
                await db.execute(
                    select(APVendor).where(APVendor.id == po.vendor_id, APVendor.tenant_id == tenant_id).with_for_update()
                )
            ).scalar_one()

            bill_number = await crud_numbering.generate_next_number(db, tenant_id, _AP_BILL_ENTITY_TYPE)
            ap_bill = APBill(
                tenant_id=tenant_id,
                vendor_id=vendor.id,
                bill_number=bill_number,
                amount=received_value,
                due_date=datetime.now(timezone.utc) + timedelta(days=_DEFAULT_BILL_DUE_DAYS),
                status="UNPAID",
            )
            db.add(ap_bill)
            vendor.outstanding_amount = Decimal(str(vendor.outstanding_amount)) + received_value

            await db.flush()
            await db.refresh(po)
            await db.refresh(po, ["lines"])
            await db.refresh(ap_bill)

            await enqueue_event(db, tenant_id, "purchase_order.received", {
                "purchase_order_id": str(po.id),
                "tenant_id": str(tenant_id),
                "vendor_id": str(vendor.id),
                "ap_bill_id": str(ap_bill.id),
                "received_value": str(received_value),
                "status": po.status.value,
            })

            response_body = {
                "purchase_order": {
                    "id": str(po.id),
                    "tenant_id": str(tenant_id),
                    "vendor_id": str(po.vendor_id),
                    "warehouse_id": str(po.warehouse_id),
                    "po_number": po.po_number,
                    "status": po.status.value,
                    "expected_date": po.expected_date.isoformat() if po.expected_date else None,
                    "created_by": str(po.created_by) if po.created_by else None,
                    "created_at": po.created_at.isoformat(),
                    "updated_at": po.updated_at.isoformat(),
                    "lines": [
                        {
                            "id": str(l.id), "item_id": str(l.item_id),
                            "quantity": float(l.quantity), "unit_cost": str(l.unit_cost),
                            "quantity_received": float(l.quantity_received),
                        }
                        for l in po.lines
                    ],
                },
                "ap_bill_id": str(ap_bill.id),
                "ap_bill_amount": str(ap_bill.amount),
            }

            if claim.should_complete:
                await complete_idempotency_key(db, tenant_id, _RECEIVE_ENDPOINT, idempotency_key, po.id, response_body)
    except Exception:
        # See sales_fulfillment.py's create_invoice_with_stock_deduction
        # for the full contract this mirrors: the `async with db.begin():`
        # block above has already rolled back by the time we get here, so
        # this is safe to call outside any open transaction.
        if claim.should_complete:
            await release_idempotency_key(db, tenant_id, _RECEIVE_ENDPOINT, idempotency_key)
        raise

    return response_body


async def get_vendor_detail(db: AsyncSession, tenant_id: uuid.UUID, vendor_id: uuid.UUID) -> dict[str, Any]:
    vendor = (
        await db.execute(select(APVendor).where(APVendor.id == vendor_id, APVendor.tenant_id == tenant_id))
    ).scalar_one_or_none()
    if vendor is None:
        raise HTTPException(status_code=404, detail=f"Vendor '{vendor_id}' not found.")

    bills = (
        await db.execute(
            select(APBill)
            .where(APBill.vendor_id == vendor_id, APBill.tenant_id == tenant_id)
            .order_by(APBill.created_at.desc())
        )
    ).scalars().all()

    purchase_orders = (
        await db.execute(
            select(PurchaseOrder)
            .where(PurchaseOrder.vendor_id == vendor_id, PurchaseOrder.tenant_id == tenant_id)
            .order_by(PurchaseOrder.created_at.desc())
        )
    ).scalars().all()
    for po in purchase_orders:
        await db.refresh(po, ["lines"])

    return {
        "id": vendor.id,
        "name": vendor.name,
        "email": vendor.email,
        "phone": vendor.phone,
        "outstanding_amount": vendor.outstanding_amount,
        "bills": [
            {"id": b.id, "bill_number": b.bill_number, "amount": b.amount, "status": b.status, "due_date": b.due_date}
            for b in bills
        ],
        "purchase_orders": [
            {
                "id": po.id, "po_number": po.po_number, "status": po.status, "created_at": po.created_at,
                "total_value": sum((Decimal(str(l.quantity)) * l.unit_cost for l in po.lines), Decimal("0.00")),
            }
            for po in purchase_orders
        ],
    }
