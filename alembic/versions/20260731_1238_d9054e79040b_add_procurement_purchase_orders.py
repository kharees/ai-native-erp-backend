"""add_procurement_purchase_orders

Adds the minimal Procurement module: procurement_purchase_orders and
procurement_purchase_order_lines. See app/models/procurement.py and
app/services/procurement.py for the full create -> receive -> stock
update -> AP bill lifecycle this backs.

Revision ID: d9054e79040b
Revises: f9b3c18615d9
Create Date: 2026-07-31 12:38:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'd9054e79040b'
down_revision: Union[str, None] = 'f9b3c18615d9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'procurement_purchase_orders',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('vendor_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('warehouse_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('po_number', sa.String(length=64), nullable=False),
        sa.Column(
            'status',
            sa.Enum('DRAFT', 'SENT', 'PARTIALLY_RECEIVED', 'RECEIVED', 'CANCELLED', name='procurement_po_status'),
            nullable=False,
        ),
        sa.Column('expected_date', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_by', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['vendor_id'], ['finance_ap_vendors.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['warehouse_id'], ['universal_warehouses.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['created_by'], ['user_accounts.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('tenant_id', 'po_number', name='uq_tenant_po_number'),
    )
    op.create_index(op.f('ix_procurement_purchase_orders_tenant_id'), 'procurement_purchase_orders', ['tenant_id'])
    op.create_index(op.f('ix_procurement_purchase_orders_vendor_id'), 'procurement_purchase_orders', ['vendor_id'])
    op.create_index(op.f('ix_procurement_purchase_orders_warehouse_id'), 'procurement_purchase_orders', ['warehouse_id'])

    op.create_table(
        'procurement_purchase_order_lines',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('purchase_order_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('item_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('quantity', sa.Numeric(15, 4), nullable=False),
        sa.Column('unit_cost', sa.Numeric(15, 2), nullable=False),
        sa.Column('quantity_received', sa.Numeric(15, 4), server_default=sa.text('0'), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['purchase_order_id'], ['procurement_purchase_orders.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['item_id'], ['universal_item_master.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_procurement_purchase_order_lines_tenant_id'), 'procurement_purchase_order_lines', ['tenant_id'])
    op.create_index(op.f('ix_procurement_purchase_order_lines_purchase_order_id'), 'procurement_purchase_order_lines', ['purchase_order_id'])
    op.create_index(op.f('ix_procurement_purchase_order_lines_item_id'), 'procurement_purchase_order_lines', ['item_id'])


def downgrade() -> None:
    op.drop_table('procurement_purchase_order_lines')
    op.drop_table('procurement_purchase_orders')
    op.execute('DROP TYPE IF EXISTS procurement_po_status')
