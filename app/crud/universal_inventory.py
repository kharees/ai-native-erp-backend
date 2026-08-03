import uuid
from sqlalchemy import select, func, update, exc, or_
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.pagination import paginate
from app.models.universal_inventory import (
    UniversalCategory,
    UniversalBrand,
    UniversalUOM,
    UniversalItemMaster,
    UniversalItemAlias,
)
from app.schemas.universal_inventory import (
    UniversalCategoryCreate, UniversalCategoryUpdate,
    UniversalBrandCreate, UniversalBrandUpdate,
    UniversalUOMCreate, UniversalUOMUpdate,
    UniversalItemMasterCreate, UniversalItemMasterUpdate,
    UniversalItemAliasCreate, ItemAliasType,
)

# Helpers
async def get_paginated(
    db: AsyncSession, model, tenant_id: uuid.UUID, limit: int, offset: int
):
    count_stmt = select(func.count(model.id)).where(model.tenant_id == tenant_id, model.is_active == True)
    total = (await db.execute(count_stmt)).scalar_one()

    stmt = select(model).where(model.tenant_id == tenant_id, model.is_active == True).order_by(model.created_at.desc()).limit(limit).offset(offset)
    items = (await db.execute(stmt)).scalars().all()
    
    return items, total

# Category CRUD
async def create_category(db: AsyncSession, tenant_id: uuid.UUID, payload: UniversalCategoryCreate) -> UniversalCategory:
    obj = UniversalCategory(tenant_id=tenant_id, **payload.model_dump())
    db.add(obj)
    await db.flush()
    await db.refresh(obj)
    return obj

async def get_category(db: AsyncSession, tenant_id: uuid.UUID, id: uuid.UUID) -> UniversalCategory | None:
    stmt = select(UniversalCategory).where(UniversalCategory.id == id, UniversalCategory.tenant_id == tenant_id, UniversalCategory.is_active == True)
    return (await db.execute(stmt)).scalar_one_or_none()

async def list_categories(db: AsyncSession, tenant_id: uuid.UUID, limit: int, offset: int):
    return await get_paginated(db, UniversalCategory, tenant_id, limit, offset)

async def update_category(db: AsyncSession, tenant_id: uuid.UUID, id: uuid.UUID, payload: UniversalCategoryUpdate) -> UniversalCategory | None:
    update_data = payload.model_dump(exclude_unset=True)
    if not update_data:
        return await get_category(db, tenant_id, id)
    stmt = update(UniversalCategory).where(UniversalCategory.id == id, UniversalCategory.tenant_id == tenant_id).values(**update_data).returning(UniversalCategory)
    res = (await db.execute(stmt)).scalar_one_or_none()
    await db.flush()
    return res

async def delete_category(db: AsyncSession, tenant_id: uuid.UUID, id: uuid.UUID) -> bool:
    stmt = update(UniversalCategory).where(UniversalCategory.id == id, UniversalCategory.tenant_id == tenant_id).values(is_active=False)
    res = await db.execute(stmt)
    await db.flush()
    return res.rowcount > 0

# Brand CRUD
async def create_brand(db: AsyncSession, tenant_id: uuid.UUID, payload: UniversalBrandCreate) -> UniversalBrand:
    obj = UniversalBrand(tenant_id=tenant_id, **payload.model_dump())
    db.add(obj)
    await db.flush()
    await db.refresh(obj)
    return obj

async def get_brand(db: AsyncSession, tenant_id: uuid.UUID, id: uuid.UUID) -> UniversalBrand | None:
    stmt = select(UniversalBrand).where(UniversalBrand.id == id, UniversalBrand.tenant_id == tenant_id, UniversalBrand.is_active == True)
    return (await db.execute(stmt)).scalar_one_or_none()

async def list_brands(db: AsyncSession, tenant_id: uuid.UUID, limit: int, offset: int):
    return await get_paginated(db, UniversalBrand, tenant_id, limit, offset)

async def update_brand(db: AsyncSession, tenant_id: uuid.UUID, id: uuid.UUID, payload: UniversalBrandUpdate) -> UniversalBrand | None:
    update_data = payload.model_dump(exclude_unset=True)
    if not update_data:
        return await get_brand(db, tenant_id, id)
    stmt = update(UniversalBrand).where(UniversalBrand.id == id, UniversalBrand.tenant_id == tenant_id).values(**update_data).returning(UniversalBrand)
    res = (await db.execute(stmt)).scalar_one_or_none()
    await db.flush()
    return res

async def delete_brand(db: AsyncSession, tenant_id: uuid.UUID, id: uuid.UUID) -> bool:
    stmt = update(UniversalBrand).where(UniversalBrand.id == id, UniversalBrand.tenant_id == tenant_id).values(is_active=False)
    res = await db.execute(stmt)
    await db.flush()
    return res.rowcount > 0

# UOM CRUD
async def create_uom(db: AsyncSession, tenant_id: uuid.UUID, payload: UniversalUOMCreate) -> UniversalUOM:
    obj = UniversalUOM(tenant_id=tenant_id, **payload.model_dump())
    db.add(obj)
    await db.flush()
    await db.refresh(obj)
    return obj

async def get_uom(db: AsyncSession, tenant_id: uuid.UUID, id: uuid.UUID) -> UniversalUOM | None:
    stmt = select(UniversalUOM).where(UniversalUOM.id == id, UniversalUOM.tenant_id == tenant_id, UniversalUOM.is_active == True)
    return (await db.execute(stmt)).scalar_one_or_none()

async def list_uoms(db: AsyncSession, tenant_id: uuid.UUID, limit: int, offset: int):
    return await get_paginated(db, UniversalUOM, tenant_id, limit, offset)

async def update_uom(db: AsyncSession, tenant_id: uuid.UUID, id: uuid.UUID, payload: UniversalUOMUpdate) -> UniversalUOM | None:
    update_data = payload.model_dump(exclude_unset=True)
    if not update_data:
        return await get_uom(db, tenant_id, id)
    stmt = update(UniversalUOM).where(UniversalUOM.id == id, UniversalUOM.tenant_id == tenant_id).values(**update_data).returning(UniversalUOM)
    res = (await db.execute(stmt)).scalar_one_or_none()
    await db.flush()
    return res

async def delete_uom(db: AsyncSession, tenant_id: uuid.UUID, id: uuid.UUID) -> bool:
    stmt = update(UniversalUOM).where(UniversalUOM.id == id, UniversalUOM.tenant_id == tenant_id).values(is_active=False)
    res = await db.execute(stmt)
    await db.flush()
    return res.rowcount > 0

# Item Master CRUD
async def create_item(db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID | None, payload: UniversalItemMasterCreate) -> UniversalItemMaster:
    obj = UniversalItemMaster(
        tenant_id=tenant_id,
        created_by=user_id,
        **payload.model_dump()
    )
    db.add(obj)
    await db.flush()
    await db.refresh(obj)
    return obj

async def get_item(db: AsyncSession, tenant_id: uuid.UUID, id: uuid.UUID) -> UniversalItemMaster | None:
    stmt = select(UniversalItemMaster).where(UniversalItemMaster.id == id, UniversalItemMaster.tenant_id == tenant_id, UniversalItemMaster.is_active == True)
    return (await db.execute(stmt)).scalar_one_or_none()

async def list_items(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    limit: int,
    offset: int,
    category_id: uuid.UUID | None = None,
    status: str | None = None,
    search: str | None = None
):
    stmt = select(UniversalItemMaster).where(
        UniversalItemMaster.tenant_id == tenant_id,
        UniversalItemMaster.is_active == True
    )

    if category_id:
        stmt = stmt.where(UniversalItemMaster.category_id == category_id)
    if status:
        stmt = stmt.where(UniversalItemMaster.status == status)
    if search:
        search_pattern = f"%{search}%"
        stmt = stmt.where(
            (func.lower(UniversalItemMaster.name).like(search_pattern.lower())) |
            (func.lower(UniversalItemMaster.sku).like(search_pattern.lower())) |
            (func.lower(UniversalItemMaster.item_code).like(search_pattern.lower()))
        )

    return await paginate(db, stmt, UniversalItemMaster.created_at.desc(), limit, offset)

async def update_item(db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID | None, id: uuid.UUID, payload: UniversalItemMasterUpdate) -> UniversalItemMaster | None:
    update_data = payload.model_dump(exclude_unset=True)
    if not update_data:
        return await get_item(db, tenant_id, id)
    
    update_data["updated_by"] = user_id
    stmt = update(UniversalItemMaster).where(UniversalItemMaster.id == id, UniversalItemMaster.tenant_id == tenant_id).values(**update_data).returning(UniversalItemMaster)
    
    res = (await db.execute(stmt)).scalar_one_or_none()
    await db.flush()
    return res

async def delete_item(db: AsyncSession, tenant_id: uuid.UUID, id: uuid.UUID) -> bool:
    stmt = update(UniversalItemMaster).where(UniversalItemMaster.id == id, UniversalItemMaster.tenant_id == tenant_id).values(is_active=False)
    res = await db.execute(stmt)
    await db.flush()
    return res.rowcount > 0

# Item Alias CRUD
async def add_item_alias(
    db: AsyncSession, tenant_id: uuid.UUID, item_id: uuid.UUID, alias_code: str,
    alias_type: ItemAliasType | str, source: str | None = None,
) -> UniversalItemAlias:
    obj = UniversalItemAlias(
        tenant_id=tenant_id, item_id=item_id, alias_code=alias_code,
        alias_type=alias_type.value if isinstance(alias_type, ItemAliasType) else alias_type,
        source=source,
    )
    db.add(obj)
    await db.flush()
    await db.refresh(obj)
    return obj

async def list_item_aliases(db: AsyncSession, tenant_id: uuid.UUID, item_id: uuid.UUID) -> list[UniversalItemAlias]:
    stmt = select(UniversalItemAlias).where(
        UniversalItemAlias.tenant_id == tenant_id, UniversalItemAlias.item_id == item_id,
    ).order_by(UniversalItemAlias.created_at.desc())
    return list((await db.execute(stmt)).scalars().all())

async def delete_item_alias(db: AsyncSession, tenant_id: uuid.UUID, item_id: uuid.UUID, alias_id: uuid.UUID) -> bool:
    stmt = select(UniversalItemAlias).where(
        UniversalItemAlias.id == alias_id, UniversalItemAlias.tenant_id == tenant_id,
        UniversalItemAlias.item_id == item_id,
    )
    obj = (await db.execute(stmt)).scalar_one_or_none()
    if obj is None:
        return False
    await db.delete(obj)
    await db.flush()
    return True

async def find_item_by_any_code(db: AsyncSession, tenant_id: uuid.UUID, code: str) -> UniversalItemMaster | None:
    """The single shared exact-match resolver for part numbers -- used by
    both manual search (search_item, once wired) and the photo-capture
    pipeline (app/services/order_capture.py's _match_line_item). Checks
    UniversalItemMaster's own identifiers first (sku, item_code, barcode),
    then falls back to UniversalItemAlias (OEM/AFTERMARKET/COMPETITOR/
    BARCODE cross-references) -- always an exact, case-insensitive match,
    never fuzzy: a part number either is the part you asked for, or it
    isn't, unlike a free-text item description."""
    normalized = code.strip()
    if not normalized:
        return None

    direct_stmt = select(UniversalItemMaster).where(
        UniversalItemMaster.tenant_id == tenant_id,
        UniversalItemMaster.is_active == True,  # noqa: E712
        or_(
            func.lower(UniversalItemMaster.sku) == normalized.lower(),
            func.lower(UniversalItemMaster.item_code) == normalized.lower(),
            func.lower(UniversalItemMaster.barcode) == normalized.lower(),
        ),
    )
    direct_match = (await db.execute(direct_stmt)).scalars().first()
    if direct_match is not None:
        return direct_match

    alias_stmt = (
        select(UniversalItemMaster)
        .join(UniversalItemAlias, UniversalItemAlias.item_id == UniversalItemMaster.id)
        .where(
            UniversalItemAlias.tenant_id == tenant_id,
            UniversalItemMaster.is_active == True,  # noqa: E712
            func.lower(UniversalItemAlias.alias_code) == normalized.lower(),
        )
    )
    return (await db.execute(alias_stmt)).scalars().first()
