from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from app.models.procurement import PurchaseOrderStatus

T = TypeVar("T")


class PaginationMeta(BaseModel):
    total: int
    limit: int
    offset: int
    has_more: bool


class PaginatedResponse(BaseModel, Generic[T]):
    items: list[T]
    meta: PaginationMeta


# --- Purchase Order Line ---
class PurchaseOrderLineCreate(BaseModel):
    item_id: uuid.UUID
    # Numeric(15, 4) on the DB side, matching every other item-quantity
    # field in this codebase (universal_sales.py's quantity, etc.) -- not
    # money, so float, not Decimal (see sales_fulfillment.py's own module
    # docstring for the full rationale).
    quantity: float = Field(..., gt=0)
    unit_cost: Decimal = Field(..., ge=0, max_digits=15, decimal_places=2)


class PurchaseOrderLineResponse(BaseModel):
    id: uuid.UUID
    item_id: uuid.UUID
    quantity: float
    unit_cost: Decimal
    quantity_received: float
    model_config = ConfigDict(from_attributes=True)


# --- Purchase Order ---
class PurchaseOrderCreate(BaseModel):
    vendor_id: uuid.UUID
    warehouse_id: uuid.UUID
    expected_date: datetime | None = None
    lines: list[PurchaseOrderLineCreate] = Field(..., min_length=1)


class PurchaseOrderResponse(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    vendor_id: uuid.UUID
    warehouse_id: uuid.UUID
    po_number: str
    status: PurchaseOrderStatus
    expected_date: datetime | None
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    lines: list[PurchaseOrderLineResponse] = []
    model_config = ConfigDict(from_attributes=True)


# --- Receiving ---
class ReceiveLineItem(BaseModel):
    """One line's worth of stock actually being received in this call --
    a purchase order line id (not item_id: a PO can't have two lines for
    the same item disambiguated any other way) plus the quantity arriving
    right now. May be less than the line's remaining (quantity -
    quantity_received) for a partial receipt; validated server-side, not
    trusted at face value (see receive_purchase_order)."""
    line_id: uuid.UUID
    quantity: float = Field(..., gt=0)


class PurchaseOrderReceiveRequest(BaseModel):
    lines: list[ReceiveLineItem] = Field(..., min_length=1)


class PurchaseOrderReceiveResponse(BaseModel):
    purchase_order: PurchaseOrderResponse
    ap_bill_id: uuid.UUID
    ap_bill_amount: Decimal


# --- Vendor detail (task 5: outstanding + PO history) ---
class VendorPurchaseOrderSummary(BaseModel):
    id: uuid.UUID
    po_number: str
    status: PurchaseOrderStatus
    created_at: datetime
    total_value: Decimal


class VendorAPBillSummary(BaseModel):
    id: uuid.UUID
    bill_number: str
    amount: Decimal
    status: str
    due_date: datetime


class VendorDetailResponse(BaseModel):
    id: uuid.UUID
    name: str
    email: str | None
    phone: str | None
    outstanding_amount: Decimal
    purchase_orders: list[VendorPurchaseOrderSummary]
    bills: list[VendorAPBillSummary]
