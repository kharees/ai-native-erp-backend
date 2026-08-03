from sqlalchemy import *
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID, JSONB
import uuid
from app.core.database import Base


# --- UniversalBrand ---
from sqlalchemy import *
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import UUID, JSONB
import uuid
from app.core.database import Base

class UniversalBrand(Base):
    __tablename__ = 'universal_brands'
    id = mapped_column(UUID(), primary_key=True, nullable=False, server_default=text('uuid_generate_v4()'), )
    tenant_id = mapped_column(UUID(), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True, )
    name = mapped_column(String(length=255), nullable=False, )
    description = mapped_column(Text(), nullable=True, )
    website = mapped_column(String(length=255), nullable=True, )
    logo_url = mapped_column(String(length=1024), nullable=True, )
    is_active = mapped_column(Boolean(), nullable=False, server_default=text('TRUE'), )
    created_at = mapped_column(DateTime(timezone=True), nullable=False, server_default=text('now()'), )
    updated_at = mapped_column(DateTime(timezone=True), nullable=False, server_default=text('now()'), )

# --- UniversalCategory ---
from sqlalchemy import *
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import UUID, JSONB
import uuid
from app.core.database import Base

class UniversalCategory(Base):
    __tablename__ = 'universal_categories'
    id = mapped_column(UUID(), primary_key=True, nullable=False, server_default=text('uuid_generate_v4()'), )
    tenant_id = mapped_column(UUID(), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True, )
    name = mapped_column(String(length=255), nullable=False, )
    description = mapped_column(Text(), nullable=True, )
    parent_id = mapped_column(UUID(), ForeignKey("universal_categories.id", ondelete="SET NULL"), nullable=True, )
    is_active = mapped_column(Boolean(), nullable=False, server_default=text('TRUE'), )
    created_at = mapped_column(DateTime(timezone=True), nullable=False, server_default=text('now()'), )
    updated_at = mapped_column(DateTime(timezone=True), nullable=False, server_default=text('now()'), )

# --- UniversalItemMaster ---
from sqlalchemy import *
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import UUID, JSONB
import uuid
from app.core.database import Base

class UniversalItemMaster(Base):
    __tablename__ = 'universal_item_master'
    id = mapped_column(UUID(), primary_key=True, nullable=False, server_default=text('uuid_generate_v4()'), )
    tenant_id = mapped_column(UUID(), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True, )
    item_code = mapped_column(String(length=64), nullable=False, )
    sku = mapped_column(String(length=64), nullable=False, )
    barcode = mapped_column(String(length=128), nullable=True, )
    qr_code = mapped_column(String(length=128), nullable=True, )
    name = mapped_column(String(length=255), nullable=False, )
    short_name = mapped_column(String(length=128), nullable=True, )
    description = mapped_column(Text(), nullable=True, )
    status = mapped_column(String(length=32), nullable=False, server_default=text("'draft'"), )
    is_active = mapped_column(Boolean(), nullable=False, server_default=text('TRUE'), )
    category_id = mapped_column(UUID(), ForeignKey("universal_categories.id", ondelete="SET NULL"), nullable=True, )
    brand_id = mapped_column(UUID(), ForeignKey("universal_brands.id", ondelete="SET NULL"), nullable=True, )
    uom_id = mapped_column(UUID(), ForeignKey("universal_uoms.id", ondelete="SET NULL"), nullable=True, )
    images = mapped_column(ARRAY(Text()), nullable=False, server_default=text("'{}'::text[]"), )
    documents = mapped_column(ARRAY(Text()), nullable=False, server_default=text("'{}'::text[]"), )
    notes = mapped_column(Text(), nullable=True, )
    variants = mapped_column(JSONB(astext_type=Text()), nullable=False, server_default=text("'{}'::jsonb"), )
    attributes = mapped_column(JSONB(astext_type=Text()), nullable=False, server_default=text("'{}'::jsonb"), )
    created_by = mapped_column(UUID(), ForeignKey("user_accounts.id", ondelete="SET NULL"), nullable=True, )
    updated_by = mapped_column(UUID(), ForeignKey("user_accounts.id", ondelete="SET NULL"), nullable=True, )
    created_at = mapped_column(DateTime(timezone=True), nullable=False, server_default=text('now()'), )
    updated_at = mapped_column(DateTime(timezone=True), nullable=False, server_default=text('now()'), )

# --- UniversalItemAlias ---
from sqlalchemy import *
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import UUID, JSONB, ENUM as PG_ENUM
import uuid
from app.core.database import Base

# create_type=False: the CREATE TYPE itself lives in the migration's
# idempotent DO block, not here -- generic sa.Enum's create_type=False is
# not honored by Alembic's op.create_table() in this repo (see
# 20260717_2134_c586bd7b10bd_add_captured_order_drafts.py), so every enum
# column in this codebase uses the dialect-specific postgresql ENUM.
_item_alias_type_enum = PG_ENUM(
    "OEM", "AFTERMARKET", "COMPETITOR", "BARCODE",
    name="universal_item_alias_type", create_type=False,
)

class UniversalItemAlias(Base):
    """A part-number variant (OEM, aftermarket, competitor cross-reference,
    or a scanned barcode) that resolves to the same catalog item --
    app/crud/universal_inventory.py's find_item_by_any_code is the single
    place that consults this table, so both manual search and the
    photo-capture pipeline (app/services/order_capture.py) resolve
    aliases the same way."""
    __tablename__ = 'universal_item_aliases'
    id = mapped_column(UUID(), primary_key=True, nullable=False, server_default=text('uuid_generate_v4()'), )
    tenant_id = mapped_column(UUID(), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True, )
    item_id = mapped_column(UUID(), ForeignKey("universal_item_master.id", ondelete="CASCADE"), nullable=False, index=True, )
    alias_code = mapped_column(String(length=64), nullable=False, )
    alias_type = mapped_column(_item_alias_type_enum, nullable=False, )
    # Manufacturer/brand this alias code belongs to, e.g. "Bosch" for an
    # OEM code or "Denso" for an aftermarket equivalent -- optional since
    # a BARCODE alias typically has no meaningful "source".
    source = mapped_column(String(length=128), nullable=True, )
    created_at = mapped_column(DateTime(timezone=True), nullable=False, server_default=text('now()'), )
    updated_at = mapped_column(DateTime(timezone=True), nullable=False, server_default=text('now()'), )

# --- UniversalUOM ---
from sqlalchemy import *
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import UUID, JSONB
import uuid
from app.core.database import Base

class UniversalUOM(Base):
    __tablename__ = 'universal_uoms'
    id = mapped_column(UUID(), primary_key=True, nullable=False, server_default=text('uuid_generate_v4()'), )
    tenant_id = mapped_column(UUID(), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True, )
    name = mapped_column(String(length=128), nullable=False, )
    abbreviation = mapped_column(String(length=32), nullable=False, )
    base_uom_id = mapped_column(UUID(), ForeignKey("universal_uoms.id", ondelete="SET NULL"), nullable=True, )
    conversion_factor = mapped_column(Numeric(precision=18, scale=6), nullable=False, server_default=text('1.0'), )
    decimal_precision = mapped_column(Integer(), nullable=False, server_default=text('0'), )
    is_active = mapped_column(Boolean(), nullable=False, server_default=text('TRUE'), )
    created_at = mapped_column(DateTime(timezone=True), nullable=False, server_default=text('now()'), )
    updated_at = mapped_column(DateTime(timezone=True), nullable=False, server_default=text('now()'), )
