"""add_universal_item_aliases

Revision ID: 0bf6bf4709cf
Revises: 20c7c9f27135
Create Date: 2026-07-19 14:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '0bf6bf4709cf'
down_revision: Union[str, None] = '20c7c9f27135'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Idempotent DO block + postgresql.ENUM(..., create_type=False) on the
    # column -- generic sa.Enum's create_type=False is not honored by
    # Alembic's op.create_table() in this repo (see
    # 20260717_2134_c586bd7b10bd_add_captured_order_drafts.py for the
    # original diagnosis); every enum column here follows that pattern.
    op.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_type WHERE typname = 'universal_item_alias_type'
            ) THEN
                CREATE TYPE public.universal_item_alias_type AS ENUM (
                    'OEM', 'AFTERMARKET', 'COMPETITOR', 'BARCODE'
                );
            END IF;
        END
        $$;
    """)

    op.create_table(
        "universal_item_aliases",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("item_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("universal_item_master.id", ondelete="CASCADE"), nullable=False),
        sa.Column("alias_code", sa.String(length=64), nullable=False),
        sa.Column(
            "alias_type",
            postgresql.ENUM(
                "OEM", "AFTERMARKET", "COMPETITOR", "BARCODE",
                name="universal_item_alias_type",
                create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("source", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_universal_item_aliases_tenant_id", "universal_item_aliases", ["tenant_id"])
    op.create_index("ix_universal_item_aliases_item_id", "universal_item_aliases", ["item_id"])
    # find_item_by_any_code (app/crud/universal_inventory.py) does an
    # exact, case-insensitive lookup by alias_code scoped to tenant_id on
    # every call -- this is the index that keeps that a real index scan.
    op.create_index(
        "ix_universal_item_aliases_tenant_code", "universal_item_aliases", ["tenant_id", "alias_code"],
    )


def downgrade() -> None:
    op.drop_index("ix_universal_item_aliases_tenant_code", table_name="universal_item_aliases")
    op.drop_index("ix_universal_item_aliases_item_id", table_name="universal_item_aliases")
    op.drop_index("ix_universal_item_aliases_tenant_id", table_name="universal_item_aliases")
    op.drop_table("universal_item_aliases")
    op.execute("DROP TYPE IF EXISTS public.universal_item_alias_type")
