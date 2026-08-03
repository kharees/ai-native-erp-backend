"""add_stock_reservations_and_tenant_allow_negative_stock

Revision ID: 50b6c28e30c0
Revises: e8f0a2b4c6d9
Create Date: 2026-07-17 20:37:41.133685

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '50b6c28e30c0'
down_revision: Union[str, None] = 'e8f0a2b4c6d9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "tenants",
        sa.Column(
            "allow_negative_stock",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
            comment=(
                "Whether app/services/sales_fulfillment.py's "
                "create_invoice_with_stock_deduction allows an oversell "
                "(with the shortfall reported) instead of blocking it."
            ),
        ),
    )

    op.create_table(
        "stock_reservations",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True,
            server_default=sa.text("uuid_generate_v4()"),
        ),
        sa.Column(
            "tenant_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "item_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey("universal_item_master.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "warehouse_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey("universal_warehouses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "quotation_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey("universal_sales_quotations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("quantity", sa.Numeric(15, 4), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_stock_reservations_tenant_id", "stock_reservations", ["tenant_id"])
    op.create_index("ix_stock_reservations_item_id", "stock_reservations", ["item_id"])
    op.create_index("ix_stock_reservations_warehouse_id", "stock_reservations", ["warehouse_id"])
    op.create_index("ix_stock_reservations_quotation_id", "stock_reservations", ["quotation_id"])
    # Availability checks (app/services/sales_fulfillment.py's
    # _get_available_quantity) filter by tenant_id/item_id/warehouse_id and
    # expires_at > now() together on every call -- a composite index on the
    # three lookup columns keeps that a real index scan rather than a full
    # table scan as reservations accumulate.
    op.create_index(
        "ix_stock_reservations_lookup", "stock_reservations",
        ["tenant_id", "item_id", "warehouse_id", "expires_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_stock_reservations_lookup", table_name="stock_reservations")
    op.drop_index("ix_stock_reservations_quotation_id", table_name="stock_reservations")
    op.drop_index("ix_stock_reservations_warehouse_id", table_name="stock_reservations")
    op.drop_index("ix_stock_reservations_item_id", table_name="stock_reservations")
    op.drop_index("ix_stock_reservations_tenant_id", table_name="stock_reservations")
    op.drop_table("stock_reservations")
    op.drop_column("tenants", "allow_negative_stock")
