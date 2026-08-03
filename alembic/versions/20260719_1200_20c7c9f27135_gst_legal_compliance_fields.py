"""gst_legal_compliance_fields

Revision ID: 20c7c9f27135
Revises: c586bd7b10bd
Create Date: 2026-07-19 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '20c7c9f27135'
down_revision: Union[str, None] = 'c586bd7b10bd'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # --- Tenant: structured GST fields (not company_info JSONB) --------
    op.add_column("tenants", sa.Column(
        "gstin", sa.String(length=15), nullable=True,
        comment="Seller's GSTIN -- read by app/services/gst_compliance.py to determine place of supply.",
    ))
    op.add_column("tenants", sa.Column("legal_name", sa.String(length=255), nullable=True))
    op.add_column("tenants", sa.Column("trade_name", sa.String(length=255), nullable=True))
    op.add_column("tenants", sa.Column(
        "state_code", sa.String(length=2), nullable=True,
        comment="First 2 digits of gstin (GST state code) -- kept in sync by the API layer, not a generated column.",
    ))
    op.add_column("tenants", sa.Column(
        "registration_type", sa.String(length=20), nullable=False, server_default=sa.text("'regular'"),
    ))
    op.add_column("tenants", sa.Column(
        "composition_scheme", sa.Boolean(), nullable=False, server_default=sa.text("false"),
        comment=(
            "Composition-scheme tenants don't collect itemized CGST/SGST/IGST "
            "on invoices -- create_invoice_with_stock_deduction "
            "(app/services/sales_fulfillment.py) branches on this flag."
        ),
    ))

    # --- UniversalCustomer: buyer-side GST state code -------------------
    op.add_column("universal_customers", sa.Column(
        "state_code", sa.String(length=2), nullable=True,
        comment="Buyer's GST state code -- derived from gst_number when present, else settable directly for unregistered customers.",
    ))

    # --- UniversalTaxConfiguration: reverse charge -----------------------
    op.add_column("universal_tax_configurations", sa.Column(
        "reverse_charge_applicable", sa.Boolean(), nullable=False, server_default=sa.text("false"),
    ))

    # --- UniversalNumberSeries: gapless per-(tenant, entity_type,
    # financial_year) numbering requires a real uniqueness guarantee so
    # generate_next_number's auto-provisioning INSERT ... ON CONFLICT DO
    # NOTHING has something to conflict on. Partial (branch_id IS NULL)
    # since branch-scoped series aren't used by any caller yet -- see
    # app/crud/universal_numbering.py's generate_next_number docstring.
    op.create_index(
        "uq_number_series_tenant_entity_fy_no_branch",
        "universal_number_series",
        ["tenant_id", "entity_type", "financial_year"],
        unique=True,
        postgresql_where=sa.text("branch_id IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_number_series_tenant_entity_fy_no_branch", table_name="universal_number_series")
    op.drop_column("universal_tax_configurations", "reverse_charge_applicable")
    op.drop_column("universal_customers", "state_code")
    op.drop_column("tenants", "composition_scheme")
    op.drop_column("tenants", "registration_type")
    op.drop_column("tenants", "state_code")
    op.drop_column("tenants", "trade_name")
    op.drop_column("tenants", "legal_name")
    op.drop_column("tenants", "gstin")
