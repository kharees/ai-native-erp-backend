"""add_ai_usage_logs

Revision ID: f9b3c18615d9
Revises: a3c5e7f9b1d3
Create Date: 2026-07-30 11:07:34.338916

Adds ai_usage_logs (app/models/ai_usage.py:AIUsageLog) -- backs the
per-tenant daily AI budget check and usage-summary endpoint added in
app/services/ai/usage.py / app/api/v1/endpoints/ai_usage.py. There is
currently no token/cost tracking anywhere in this codebase; a tenant
operating just under the existing per-request rate limits could otherwise
run up a large, invisible LLM bill.

Note: autogenerate against the live schema also picked up a batch of
unrelated pre-existing drift (index/enum/comment differences on
tenant_billing_invoices, tenants, universal_customers, universal_warehouses,
user_accounts, etc.) that predates this change -- trimmed out of this
migration; only the new table is included here.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'f9b3c18615d9'
down_revision: Union[str, None] = 'a3c5e7f9b1d3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'ai_usage_logs',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('tenant_id', sa.UUID(), nullable=False),
        sa.Column('user_id', sa.UUID(), nullable=True),
        sa.Column('endpoint', sa.String(length=100), nullable=False),
        sa.Column('provider', sa.String(length=32), nullable=False),
        sa.Column('model_name', sa.String(length=100), nullable=False),
        sa.Column('input_tokens', sa.Integer(), nullable=False),
        sa.Column('output_tokens', sa.Integer(), nullable=False),
        sa.Column('estimated_cost_usd', sa.Numeric(precision=12, scale=6), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['user_accounts.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_ai_usage_logs_created_at'), 'ai_usage_logs', ['created_at'], unique=False)
    op.create_index(op.f('ix_ai_usage_logs_endpoint'), 'ai_usage_logs', ['endpoint'], unique=False)
    op.create_index(op.f('ix_ai_usage_logs_tenant_id'), 'ai_usage_logs', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_ai_usage_logs_user_id'), 'ai_usage_logs', ['user_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_ai_usage_logs_user_id'), table_name='ai_usage_logs')
    op.drop_index(op.f('ix_ai_usage_logs_tenant_id'), table_name='ai_usage_logs')
    op.drop_index(op.f('ix_ai_usage_logs_endpoint'), table_name='ai_usage_logs')
    op.drop_index(op.f('ix_ai_usage_logs_created_at'), table_name='ai_usage_logs')
    op.drop_table('ai_usage_logs')
