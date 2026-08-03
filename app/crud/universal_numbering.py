import uuid
from sqlalchemy import select, func, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.universal_numbering import UniversalNumberSeries
from app.schemas.universal_numbering import UniversalNumberSeriesCreate, UniversalNumberSeriesUpdate

# Default prefix/padding per entity_type when a series row doesn't exist yet
# and has to be auto-provisioned (see generate_next_number). GST tax
# invoices use a 5-digit sequence to match the mandated format
# INV/24-25/00001; anything else falls back to the old 4-digit default.
_DEFAULT_SERIES_CONFIG: dict[str, tuple[str, int]] = {
    "invoice": ("INV", 5),
    # Purchase orders: same 5-digit sequence style as invoices (see
    # app/services/procurement.py's create_purchase_order). AP bills
    # auto-generated on receipt (app/services/procurement.py's
    # receive_purchase_order) fall back to the generic 4-digit default
    # below (entity_type.upper()[:16], 4) -- no format mandate for them
    # the way GST invoice numbering has, so the fallback is fine as-is.
    "purchase_order": ("PO", 5),
}


async def create_series(db: AsyncSession, tenant_id: uuid.UUID, payload: UniversalNumberSeriesCreate) -> UniversalNumberSeries:
    obj = UniversalNumberSeries(tenant_id=tenant_id, **payload.model_dump())
    db.add(obj)
    await db.flush()
    await db.refresh(obj)
    return obj

async def get_series(db: AsyncSession, tenant_id: uuid.UUID, id: uuid.UUID) -> UniversalNumberSeries | None:
    return (await db.execute(select(UniversalNumberSeries).where(UniversalNumberSeries.id == id, UniversalNumberSeries.tenant_id == tenant_id))).scalar_one_or_none()

async def generate_next_number(
    db: AsyncSession, tenant_id: uuid.UUID, entity_type: str, financial_year: str | None = None,
) -> str:
    """Gapless, per-financial-year sequential numbering (e.g.
    INV/24-25/00001). Must be called inside the same db.begin() block as
    the record it numbers (see sales_fulfillment.py's
    create_invoice_with_stock_deduction) -- the SELECT ... FOR UPDATE row
    lock below serializes concurrent callers on the same series, and
    because the increment is only flushed (not committed) here, a caller
    whose surrounding transaction later rolls back never burns a number:
    the increment rolls back with it, so the next successful call reuses
    it instead of leaving a gap.

    Previously, a tenant's first call for a given entity_type (no series
    row yet) returned a hardcoded "{entity_type}-0001" every time without
    persisting anything -- a real duplicate-numbering bug, not just a
    missing feature. Auto-provisioning the row here (via INSERT ... ON
    CONFLICT DO NOTHING against the partial unique index on
    (tenant_id, entity_type, financial_year) WHERE branch_id IS NULL,
    then re-selecting FOR UPDATE) closes that: two concurrent first-callers
    race on the unique index instead of both minting their own "0001".
    """
    lock_stmt = select(UniversalNumberSeries).where(
        UniversalNumberSeries.tenant_id == tenant_id,
        UniversalNumberSeries.entity_type == entity_type,
        UniversalNumberSeries.financial_year.is_(financial_year) if financial_year is None
        else UniversalNumberSeries.financial_year == financial_year,
        UniversalNumberSeries.branch_id.is_(None),
        UniversalNumberSeries.is_active == True,
    ).with_for_update()

    series = (await db.execute(lock_stmt)).scalar_one_or_none()

    if series is None:
        default_prefix, default_padding = _DEFAULT_SERIES_CONFIG.get(
            entity_type, (entity_type.upper()[:16], 4)
        )
        insert_stmt = pg_insert(UniversalNumberSeries).values(
            tenant_id=tenant_id,
            entity_type=entity_type,
            branch_id=None,
            financial_year=financial_year,
            prefix=default_prefix,
            current_sequence=0,
            padding=default_padding,
            is_active=True,
        ).on_conflict_do_nothing(
            index_elements=["tenant_id", "entity_type", "financial_year"],
            index_where=UniversalNumberSeries.branch_id.is_(None),
        )
        await db.execute(insert_stmt)
        series = (await db.execute(lock_stmt)).scalar_one()

    series.current_sequence += 1
    seq_str = str(series.current_sequence).zfill(series.padding)

    formatted = series.prefix
    if series.financial_year:
        formatted += f"/{series.financial_year}"
    formatted += f"/{seq_str}"

    await db.flush()
    return formatted
