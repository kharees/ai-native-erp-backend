"""
tests/test_inventory_attributes_patch_security.py
=====================================================
Regression test for a SQL injection vulnerability in
app/crud/inventory.py::patch_inventory_attributes.

The JSONB merge-patch used to build its SQL literal via
``cast(text(f"'{patch_json_str}'"), JSONB)`` -- interpolating the
json.dumps'd patch directly into the SQL text. json.dumps does not
escape single quotes for SQL-literal purposes, so any patch value
containing an apostrophe (e.g. {"note": "it's red"}) would terminate the
SQL string literal early, and a crafted payload could inject arbitrary
SQL. The fix passes the JSON string as a bound parameter
(``cast(bindparam("attributes_patch", value=patch_json_str), JSONB)``)
instead, so it's always sent out-of-band via the driver's parameter
protocol and can never be interpreted as SQL syntax.

This test exercises the real database (same pattern as
tests/test_billing_tools.py) with a patch value containing a single
quote, and confirms the update succeeds and round-trips exactly.
"""
import uuid

import pytest
from sqlalchemy import delete, select

from app.core.database import db_session
from app.crud.inventory import patch_inventory_attributes
from app.models.inventory import InventoryItem
from app.models.tenants import Tenant
from app.schemas.inventory import AttributesPatchPayload

pytestmark = pytest.mark.asyncio


async def _make_tenant() -> uuid.UUID:
    async with db_session() as db:
        tenant = Tenant(name="Inventory Patch Test", slug=f"inv-patch-{uuid.uuid4().hex[:10]}", plan="enterprise")
        db.add(tenant)
        await db.flush()
        await db.refresh(tenant)
        return tenant.id


async def _make_item(tenant_id: uuid.UUID) -> uuid.UUID:
    async with db_session() as db:
        item = InventoryItem(
            tenant_id=tenant_id, sku=f"SQLI-{uuid.uuid4().hex[:8]}", name="Test Item",
            attributes={"template": "Retail", "size": "M"},
        )
        db.add(item)
        await db.flush()
        await db.refresh(item)
        return item.id


async def _cleanup(tenant_id: uuid.UUID) -> None:
    async with db_session() as db:
        await db.execute(delete(InventoryItem).where(InventoryItem.tenant_id == tenant_id))
        await db.execute(delete(Tenant).where(Tenant.id == tenant_id))


async def test_patch_attributes_with_apostrophe_round_trips_safely():
    """A patch value containing a single quote must merge correctly,
    not break the query or corrupt other rows/columns -- the historic
    symptom of the f-string SQL-literal injection this guards against."""
    tenant_id = await _make_tenant()
    item_id = await _make_item(tenant_id)
    try:
        payload = AttributesPatchPayload(patch={"note": "it's a 12mm o'ring", "size": "L"})

        async with db_session() as db:
            updated = await patch_inventory_attributes(
                db, item_id=item_id, tenant_id=tenant_id, payload=payload,
            )

        assert updated is not None
        assert updated.attributes["note"] == "it's a 12mm o'ring"
        assert updated.attributes["size"] == "L"
        # Shallow merge: keys not in the patch are preserved.
        assert updated.attributes["template"] == "Retail"

        # Round-trip: re-read from the database (not just the ORM's
        # in-memory RETURNING result) to prove the value was actually
        # persisted intact, not merely reflected back unpersisted.
        async with db_session() as verify_db:
            row = (await verify_db.execute(
                select(InventoryItem).where(InventoryItem.id == item_id)
            )).scalar_one()
            assert row.attributes["note"] == "it's a 12mm o'ring"
            assert row.attributes["size"] == "L"
            assert row.attributes["template"] == "Retail"
    finally:
        await _cleanup(tenant_id)


async def test_patch_attributes_with_sql_injection_payload_does_not_execute_injected_sql():
    """A patch value crafted to look like an SQL-literal breakout attempt
    must be stored as inert, literal JSON data -- not alter query
    behavior or affect any other row. Historically, a value like
    "x', tenant_id = '<other-tenant>" could have broken out of the
    interpolated string literal; with a bound parameter it's just text."""
    tenant_id = await _make_tenant()
    item_id = await _make_item(tenant_id)
    victim_tenant_id = await _make_tenant()
    victim_item_id = await _make_item(victim_tenant_id)
    try:
        malicious_note = f"'; UPDATE inventory_items SET tenant_id = '{victim_tenant_id}' WHERE '1'='1"
        payload = AttributesPatchPayload(patch={"note": malicious_note})

        async with db_session() as db:
            updated = await patch_inventory_attributes(
                db, item_id=item_id, tenant_id=tenant_id, payload=payload,
            )

        assert updated is not None
        # Stored verbatim as inert data, not executed as SQL.
        assert updated.attributes["note"] == malicious_note

        # The victim row (a different tenant's item) must be completely
        # untouched -- proof no injected UPDATE ever ran.
        async with db_session() as verify_db:
            victim_row = (await verify_db.execute(
                select(InventoryItem).where(InventoryItem.id == victim_item_id)
            )).scalar_one()
            assert victim_row.tenant_id == victim_tenant_id
            assert victim_row.attributes == {"template": "Retail", "size": "M"}
    finally:
        await _cleanup(tenant_id)
        await _cleanup(victim_tenant_id)
