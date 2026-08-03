"""
tests/test_universal_item_aliases.py
=======================================
Exercises app/crud/universal_inventory.py's find_item_by_any_code (the
shared part-number resolver) and its wiring into
app/services/order_capture.py's _match_line_item -- confirms an
aftermarket part-number alias resolves to the exact same catalog item as
its OEM equivalent, and that this resolution is exact (never fuzzy),
using the real database (same pattern as tests/test_billing_tools.py).
"""
import uuid

import pytest
from sqlalchemy import delete

from app.core.database import db_session
from app.crud import universal_inventory as crud_items
from app.models.tenants import Tenant
from app.models.universal_inventory import UniversalItemAlias, UniversalItemMaster
from app.schemas.universal_inventory import ItemAliasType
from app.services.order_capture import _match_line_item

pytestmark = pytest.mark.asyncio


async def _make_tenant() -> uuid.UUID:
    async with db_session() as db:
        tenant = Tenant(name="Alias Test Tenant", slug=f"alias-test-{uuid.uuid4().hex[:10]}", plan="enterprise")
        db.add(tenant)
        await db.flush()
        await db.refresh(tenant)
        return tenant.id


async def _make_item(tenant_id: uuid.UUID, item_code: str, sku: str, name: str) -> uuid.UUID:
    async with db_session() as db:
        item = UniversalItemMaster(tenant_id=tenant_id, item_code=item_code, sku=sku, name=name)
        db.add(item)
        await db.flush()
        await db.refresh(item)
        return item.id


async def _cleanup(tenant_id: uuid.UUID) -> None:
    async with db_session() as db:
        await db.execute(delete(UniversalItemAlias).where(UniversalItemAlias.tenant_id == tenant_id))
        await db.execute(delete(UniversalItemMaster).where(UniversalItemMaster.tenant_id == tenant_id))
        await db.execute(delete(Tenant).where(Tenant.id == tenant_id))


async def test_aftermarket_alias_resolves_to_same_item_as_oem_code():
    """The item is catalogued under its own item_code/sku; a Bosch OEM
    number and a Denso aftermarket equivalent are both registered as
    aliases. Searching by either alias, or by the item's own code, must
    resolve to the exact same item."""
    tenant_id = await _make_tenant()
    item_id = await _make_item(tenant_id, item_code="BRK-PAD-001", sku="SKU-BRK-001", name="Front Brake Pad Set")
    try:
        async with db_session() as db:
            await crud_items.add_item_alias(db, tenant_id, item_id, "0 986 494 104", ItemAliasType.OEM, source="Bosch")
            await crud_items.add_item_alias(db, tenant_id, item_id, "DP-4521", ItemAliasType.AFTERMARKET, source="Denso")

        async with db_session() as db:
            oem_match = await crud_items.find_item_by_any_code(db, tenant_id, "0 986 494 104")
            aftermarket_match = await crud_items.find_item_by_any_code(db, tenant_id, "DP-4521")
            own_code_match = await crud_items.find_item_by_any_code(db, tenant_id, "BRK-PAD-001")

        assert oem_match is not None
        assert aftermarket_match is not None
        assert oem_match.id == item_id
        assert aftermarket_match.id == item_id
        assert own_code_match.id == item_id
    finally:
        await _cleanup(tenant_id)


async def test_find_item_by_any_code_is_case_insensitive_and_exact():
    tenant_id = await _make_tenant()
    item_id = await _make_item(tenant_id, item_code="BRK-PAD-002", sku="SKU-BRK-002", name="Rear Brake Pad Set")
    try:
        async with db_session() as db:
            await crud_items.add_item_alias(db, tenant_id, item_id, "DP-9900", ItemAliasType.AFTERMARKET, source="Denso")

        async with db_session() as db:
            # Case-insensitive exact match still resolves.
            assert (await crud_items.find_item_by_any_code(db, tenant_id, "dp-9900")).id == item_id
            # A near-miss (not an exact match) must NOT resolve -- part
            # numbers match exactly or not at all, never fuzzily.
            assert await crud_items.find_item_by_any_code(db, tenant_id, "DP-9901") is None
            assert await crud_items.find_item_by_any_code(db, tenant_id, "DP-990") is None
    finally:
        await _cleanup(tenant_id)


async def test_find_item_by_any_code_returns_none_for_unknown_code():
    tenant_id = await _make_tenant()
    try:
        async with db_session() as db:
            assert await crud_items.find_item_by_any_code(db, tenant_id, "NO-SUCH-CODE") is None
    finally:
        await _cleanup(tenant_id)


async def test_order_capture_line_matcher_resolves_aftermarket_alias_with_full_confidence():
    """The photo-capture pipeline's own matcher (_match_line_item) must
    resolve an aftermarket alias exactly, with confidence 1.0 -- not a
    fuzzy name-based guess -- exactly like it already does for a direct
    item_code/sku match."""
    tenant_id = await _make_tenant()
    item_id = await _make_item(tenant_id, item_code="BRK-PAD-003", sku="SKU-BRK-003", name="Heavy Duty Brake Pad Set")
    try:
        async with db_session() as db:
            await crud_items.add_item_alias(db, tenant_id, item_id, "DP-7777", ItemAliasType.AFTERMARKET, source="Denso")

        async with db_session() as db:
            matched_id, confidence = await _match_line_item(db, tenant_id, "DP-7777")

        assert matched_id == item_id
        assert confidence == 1.0
    finally:
        await _cleanup(tenant_id)
