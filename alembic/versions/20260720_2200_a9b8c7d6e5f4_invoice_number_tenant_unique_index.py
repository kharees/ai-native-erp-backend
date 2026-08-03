"""invoice_number_tenant_unique_index

Replace the global UNIQUE constraint on universal_tax_invoices.invoice_number
with a per-tenant composite unique index (tenant_id, invoice_number).

Rationale
---------
GST law mandates that invoice numbers are unique *per registered seller*
(i.e. per tenant), not globally across all tenants in the system.  The
original global UNIQUE was over-constrained in the wrong dimension: it
prevented two different tenants from ever issuing an invoice with the same
number (irrelevant under GST), while providing no *explicit* DB-level
guarantee that a single tenant's invoices are uniquely numbered.

The per-tenant composite index:
  * Correctly encodes the GST uniqueness requirement as a hard DB constraint.
  * Acts as the final backstop behind the SELECT ... FOR UPDATE row-lock
    in app/crud/universal_numbering.py::generate_next_number -- if a bug
    ever bypassed the lock, Postgres would still reject the duplicate INSERT.
  * Allows different tenants to independently mint "INV/26-27/00001" etc.
    without false conflicts.

The old global index name on the column is "universal_tax_invoices_invoice_number_key"
(Postgres default for a UNIQUE column-level constraint).  We drop it and
replace it with the named composite index below.

Revision ID: a9b8c7d6e5f4
Revises: 0bf6bf4709cf
Create Date: 2026-07-20 22:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "a9b8c7d6e5f4"
down_revision: Union[str, None] = "0bf6bf4709cf"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ------------------------------------------------------------------
    # 1. Drop the old global UNIQUE constraint on invoice_number alone.
    #    Postgres creates this as "<tablename>_<column>_key" when you
    #    declare UNIQUE on a column without an explicit constraint name.
    #    We use op.execute rather than op.drop_constraint so we can use
    #    IF EXISTS and avoid a hard failure if a previous partial migration
    #    already removed it.
    # ------------------------------------------------------------------
    op.execute(
        """
        ALTER TABLE universal_tax_invoices
            DROP CONSTRAINT IF EXISTS universal_tax_invoices_invoice_number_key
        """
    )

    # ------------------------------------------------------------------
    # 2. Add the per-tenant composite unique index that correctly models
    #    the GST uniqueness requirement.  Using CREATE UNIQUE INDEX …
    #    ON CONFLICT DO NOTHING semantics are automatically inherited by
    #    INSERT statements that reference this index via ON CONFLICT.
    # ------------------------------------------------------------------
    op.create_index(
        "uq_tax_invoices_tenant_invoice_number",
        "universal_tax_invoices",
        ["tenant_id", "invoice_number"],
        unique=True,
    )


def downgrade() -> None:
    # Restore the old global unique index and remove the per-tenant one.
    op.drop_index("uq_tax_invoices_tenant_invoice_number", table_name="universal_tax_invoices")

    # Re-add the original single-column unique constraint.
    op.create_unique_constraint(
        "universal_tax_invoices_invoice_number_key",
        "universal_tax_invoices",
        ["invoice_number"],
    )
