"""add_warehouse_manager_id

Revision ID: d8f2a6c9e1b4
Revises: c7d1e5f4b3a2
Create Date: 2026-07-10 09:15:00.000000

Summary
-------
Same class of bug as the other fix_*_user_fks migrations
(a3f9c2d1e8b7/b4e0d3f2a9c6/c7d1e5f4b3a2): universal_warehouses.manager_id
already existed (created by u1b2c3d4e5f6_universal_warehousing, FK'd to
user_profiles.id), but create_warehouse()/update_warehouse() populate it
from the JWT-verified user_id (user_accounts.id) via UserIDDep, so every
warehouse create/update that actually set a manager raised
ForeignKeyViolationError.

Originally written as an `add_column` under the (incorrect) assumption
that the column didn't exist yet -- never caught before because nothing
had run this chain against a genuinely fresh database, where
u1b2c3d4e5f6's own manager_id column is created first and this migration
then failed on `column "manager_id" already exists` instead. Fixed to
retarget the existing FK, matching its siblings' actual pattern.
"""
from alembic import op

# revision identifiers, used by Alembic.
revision = 'd8f2a6c9e1b4'
down_revision = 'c7d1e5f4b3a2'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        'universal_warehouses_manager_id_fkey', 'universal_warehouses', schema='public', type_='foreignkey',
    )
    op.create_foreign_key(
        'universal_warehouses_manager_id_fkey', 'universal_warehouses', 'user_accounts',
        ['manager_id'], ['id'], source_schema='public', referent_schema='public', ondelete='SET NULL',
    )


def downgrade() -> None:
    op.drop_constraint('universal_warehouses_manager_id_fkey', 'universal_warehouses', schema='public', type_='foreignkey')
    op.create_foreign_key(
        'universal_warehouses_manager_id_fkey', 'universal_warehouses', 'user_profiles',
        ['manager_id'], ['id'], source_schema='public', referent_schema='public', ondelete='SET NULL',
    )
