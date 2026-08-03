"""fix_inventory_items_currency_default_to_inr

Revision ID: a3c5e7f9b1d3
Revises: f4a7c9d1e3b5
Create Date: 2026-07-30 09:30:00.000000

This app is India-only -- every other module (universal_customers,
universal_invoices, universal_sales, etc.) already defaults its currency
column to 'INR'. inventory_items.currency (the legacy Phase-1 inventory
module, app/models/inventory.py) had drifted to a 'USD' server_default,
causing every item created without an explicit currency to be tagged USD
and then rendered with a $ sign wherever its currency code drove
Intl.NumberFormat's currency symbol (see frontend/src/components/
InventoryDashboard.tsx's formatCurrency).

Only changes the column's DEFAULT for future inserts -- does not rewrite
existing 'USD' rows (a currency code is real, meaningful data once a row
exists; silently mass-rewriting it here could misrepresent items a user
deliberately priced in USD, however unlikely in this app's actual usage).
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'a3c5e7f9b1d3'
down_revision: Union[str, None] = 'f4a7c9d1e3b5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column('inventory_items', 'currency', server_default='INR')


def downgrade() -> None:
    op.alter_column('inventory_items', 'currency', server_default='USD')
