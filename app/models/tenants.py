from sqlalchemy import *
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID, JSONB
import uuid
from app.core.database import Base

class Tenant(Base):
    __tablename__ = 'tenants'
    
    id = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text('uuid_generate_v4()'))
    name = mapped_column(String(255), nullable=False)
    slug = mapped_column(String(255), nullable=False, index=True, unique=True)
    plan = mapped_column(String(64), nullable=False, server_default='free')
    company_info = mapped_column(JSONB(astext_type=Text()), nullable=False, server_default='{}')
    business_settings = mapped_column(JSONB(astext_type=Text()), nullable=False, server_default='{}')
    # Controls whether create_invoice_with_stock_deduction
    # (app/services/sales_fulfillment.py) blocks an oversell or allows it
    # through with the shortfall reported in the response instead of
    # raising. Tenant-scoped (not app/core/config.py) since this is a
    # per-tenant business policy, not process-wide config.
    allow_negative_stock = mapped_column(Boolean, nullable=False, server_default='false')

    # --- GST legal-compliance fields (structured columns, not company_info
    # JSONB) -- read by app/services/gst_compliance.py and
    # sales_fulfillment.py's create_invoice_with_stock_deduction to
    # determine place-of-supply (CGST+SGST vs IGST) and, for composition
    # tenants, to suppress itemized GST on invoices entirely. ---
    gstin = mapped_column(String(15), nullable=True)
    legal_name = mapped_column(String(255), nullable=True)
    trade_name = mapped_column(String(255), nullable=True)
    # First 2 digits of gstin (India's GST state code) -- stored rather than
    # computed on every read since it's the seller side of every place-of-
    # supply determination on every invoice line. Kept in sync with gstin by
    # the API layer (app.services.gst_compliance.derive_state_code_from_gstin),
    # not a DB trigger/generated column, matching this codebase's existing
    # style of deriving in application code (see e.g. universal_numbering's
    # formatted-number assembly).
    state_code = mapped_column(String(2), nullable=True)
    # 'regular' or 'composition' -- composition_scheme (below) is the actual
    # boolean branch point read by sales_fulfillment.py; this column is the
    # human-facing registration type it's derived from.
    registration_type = mapped_column(String(20), nullable=False, server_default=text("'regular'"))
    # Composition-scheme dealers pay GST out of pocket as a flat percentage
    # of turnover -- they do NOT collect itemized CGST/SGST/IGST from
    # customers on the invoice (see gst_compliance.py). This is the flag
    # sales_fulfillment.py actually branches on.
    composition_scheme = mapped_column(Boolean, nullable=False, server_default='false')

    is_active = mapped_column(Boolean, nullable=False, server_default='true')
    created_at = mapped_column(DateTime(timezone=True), nullable=False, server_default=text('now()'))
    updated_at = mapped_column(DateTime(timezone=True), nullable=False, server_default=text('now()'))
