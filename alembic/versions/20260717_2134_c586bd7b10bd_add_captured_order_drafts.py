"""add_captured_order_drafts

Revision ID: c586bd7b10bd
Revises: 50b6c28e30c0
Create Date: 2026-07-17 21:34:18.868176

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'c586bd7b10bd'
down_revision: Union[str, None] = '50b6c28e30c0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Idempotent DO block (matches the create_tenant_saree_inventory
    # migration's inventory_status pattern) + postgresql.ENUM with
    # create_type=False on the column below -- generic sa.Enum's
    # create_type=False is NOT honored by Alembic's op.create_table() (a
    # real, previously-diagnosed bug in this exact repo/version combo);
    # the dialect-specific postgresql.ENUM is.
    op.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_type WHERE typname = 'captured_order_draft_status'
            ) THEN
                CREATE TYPE public.captured_order_draft_status AS ENUM (
                    'PARSING', 'NEEDS_REVIEW', 'CONFIRMED', 'COMMITTED', 'REJECTED'
                );
            END IF;
        END
        $$;
    """)

    op.create_table(
        "captured_order_drafts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("customer_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("universal_customers.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("warehouse_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("universal_warehouses.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("uploaded_image_ref", sa.String(512), nullable=False),
        sa.Column("raw_extraction", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("parsed_line_items", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column(
            "status",
            postgresql.ENUM(
                "PARSING", "NEEDS_REVIEW", "CONFIRMED", "COMMITTED", "REJECTED",
                name="captured_order_draft_status",
                create_type=False,
            ),
            nullable=False,
            server_default=sa.text("'PARSING'"),
        ),
        sa.Column("resulting_invoice_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("universal_tax_invoices.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("user_accounts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_captured_order_drafts_tenant_id", "captured_order_drafts", ["tenant_id"])
    op.create_index("ix_captured_order_drafts_customer_id", "captured_order_drafts", ["customer_id"])
    op.create_index("ix_captured_order_drafts_status", "captured_order_drafts", ["status"])


def downgrade() -> None:
    op.drop_index("ix_captured_order_drafts_status", table_name="captured_order_drafts")
    op.drop_index("ix_captured_order_drafts_customer_id", table_name="captured_order_drafts")
    op.drop_index("ix_captured_order_drafts_tenant_id", table_name="captured_order_drafts")
    op.drop_table("captured_order_drafts")
    op.execute("DROP TYPE IF EXISTS public.captured_order_draft_status")
