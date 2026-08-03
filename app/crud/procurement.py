import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.procurement import PurchaseOrder, PurchaseOrderLine, PurchaseOrderStatus


async def create_purchase_order(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    vendor_id: uuid.UUID,
    warehouse_id: uuid.UUID,
    po_number: str,
    expected_date,
    created_by: uuid.UUID | None,
    lines: list[dict],
) -> PurchaseOrder:
    po = PurchaseOrder(
        tenant_id=tenant_id,
        vendor_id=vendor_id,
        warehouse_id=warehouse_id,
        po_number=po_number,
        status=PurchaseOrderStatus.DRAFT,
        expected_date=expected_date,
        created_by=created_by,
    )
    db.add(po)
    await db.flush()

    for line in lines:
        db.add(PurchaseOrderLine(tenant_id=tenant_id, purchase_order_id=po.id, **line))

    await db.flush()
    await db.refresh(po)
    await db.refresh(po, ["lines"])
    return po


async def list_purchase_orders(
    db: AsyncSession, tenant_id: uuid.UUID, limit: int = 20, offset: int = 0,
) -> tuple[list[PurchaseOrder], int]:
    stmt = (
        select(PurchaseOrder)
        .options(selectinload(PurchaseOrder.lines))
        .where(PurchaseOrder.tenant_id == tenant_id)
        .order_by(PurchaseOrder.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    count_stmt = select(func.count(PurchaseOrder.id)).where(PurchaseOrder.tenant_id == tenant_id)
    items = (await db.execute(stmt)).scalars().all()
    total = (await db.execute(count_stmt)).scalar_one()
    return list(items), total


async def get_purchase_order(
    db: AsyncSession, tenant_id: uuid.UUID, po_id: uuid.UUID,
) -> PurchaseOrder | None:
    stmt = (
        select(PurchaseOrder)
        .options(selectinload(PurchaseOrder.lines))
        .where(PurchaseOrder.id == po_id, PurchaseOrder.tenant_id == tenant_id)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def get_purchase_order_header_locked(
    db: AsyncSession, tenant_id: uuid.UUID, po_id: uuid.UUID,
) -> PurchaseOrder | None:
    """SELECT ... FOR UPDATE on just the PO header row (no eager-loaded
    lines -- a locked SELECT can't be combined with selectinload's second,
    separate query, which wouldn't inherit the lock anyway) -- serializes
    concurrent receive attempts against the same PO's status field. The
    lines themselves are locked separately, see get_purchase_order_lines_locked."""
    stmt = (
        select(PurchaseOrder)
        .where(PurchaseOrder.id == po_id, PurchaseOrder.tenant_id == tenant_id)
        .with_for_update()
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def get_purchase_order_lines_locked(
    db: AsyncSession, tenant_id: uuid.UUID, po_id: uuid.UUID,
) -> list[PurchaseOrderLine]:
    """SELECT ... FOR UPDATE on every line of this PO -- the actual
    quantity_received double-counting protection: two concurrent receive
    calls against the same PO serialize here, so the second one reads the
    first one's already-incremented quantity_received before deciding how
    much more (if any) it can accept, instead of both reading the
    pre-receipt value and racing to increment it independently."""
    stmt = (
        select(PurchaseOrderLine)
        .where(PurchaseOrderLine.purchase_order_id == po_id, PurchaseOrderLine.tenant_id == tenant_id)
        .with_for_update()
    )
    return list((await db.execute(stmt)).scalars().all())
