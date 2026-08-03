"""
app/models/procurement.py
============================
Minimal Procurement module: Purchase Orders that receive stock and feed
the existing AP accounting layer (app/models/finance_phase2.py's APVendor/
APBill). Deliberately lean -- no approval workflow, no RFQ/vendor-quote
comparison, no multi-level hierarchy. create -> receive -> stock updates
-> AP bill created is the entire lifecycle; see app/services/procurement.py.
"""
import enum
import uuid

from sqlalchemy import *
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID, JSONB

from app.core.database import Base


class PurchaseOrderStatus(str, enum.Enum):
    DRAFT = "draft"
    SENT = "sent"
    PARTIALLY_RECEIVED = "partially_received"
    RECEIVED = "received"
    CANCELLED = "cancelled"


class PurchaseOrder(Base):
    __tablename__ = 'procurement_purchase_orders'

    id = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    vendor_id = mapped_column(UUID(as_uuid=True), ForeignKey("finance_ap_vendors.id", ondelete="RESTRICT"), nullable=False, index=True)
    # The location stock is received into -- one warehouse per PO, same
    # single-location-per-document convention app/services/
    # sales_fulfillment.py's UniversalTaxInvoiceCreateWithStock uses for
    # invoices (all lines deduct/receive from the same place).
    warehouse_id = mapped_column(UUID(as_uuid=True), ForeignKey("universal_warehouses.id", ondelete="RESTRICT"), nullable=False, index=True)
    po_number = mapped_column(String(length=64), nullable=False)
    status = mapped_column(Enum(PurchaseOrderStatus, name='procurement_po_status'), nullable=False, default=PurchaseOrderStatus.DRAFT)
    expected_date = mapped_column(DateTime(timezone=True), nullable=True)
    created_by = mapped_column(UUID(as_uuid=True), ForeignKey("user_accounts.id", ondelete="SET NULL"), nullable=True)
    created_at = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    lines = relationship("PurchaseOrderLine", back_populates="purchase_order", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint('tenant_id', 'po_number', name='uq_tenant_po_number'),
    )


class PurchaseOrderLine(Base):
    __tablename__ = 'procurement_purchase_order_lines'

    id = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    purchase_order_id = mapped_column(UUID(as_uuid=True), ForeignKey("procurement_purchase_orders.id", ondelete="CASCADE"), nullable=False, index=True)
    item_id = mapped_column(UUID(as_uuid=True), ForeignKey("universal_item_master.id", ondelete="RESTRICT"), nullable=False, index=True)
    quantity = mapped_column(Numeric(15, 4), nullable=False)
    unit_cost = mapped_column(Numeric(15, 2), nullable=False)
    # Running total across possibly-multiple partial receipts -- never
    # decremented, only ever incremented by receive_purchase_order, and
    # clamped there so a second receipt against an already-fully-received
    # line can't push it past `quantity` (see that function's docstring).
    quantity_received = mapped_column(Numeric(15, 4), nullable=False, default=0)

    purchase_order = relationship("PurchaseOrder", back_populates="lines")
