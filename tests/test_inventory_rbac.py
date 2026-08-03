"""
tests/test_inventory_rbac.py
===============================
Regression coverage for the RBAC gap on app/api/v1/inventory.py (the
"general ERP inventory" router, system #1 in docs/inventory-architecture.md).

Every route in that file wrote to `inventory_items` with NO
RequirePermission dependency of any kind, so any authenticated user of any
role -- with a valid JWT for their own tenant, which every logged-in user
has -- could list, create, update, JSONB-merge-patch, or soft-delete
inventory. All 7 routes are now gated on
("LegacyInventory", "Items", <action>), mirroring the sibling legacy
router on the same table (app/api/v1/endpoints/inventory.py, which uses
("LegacyInventory", "Saree", ...)).

Follows tests/test_rbac.py's pattern: conftest.py's async_client fixture
globally stubs RequirePermission.__call__ to always return True (so
ordinary endpoint tests don't need full RBAC fixtures), so these tests
capture and restore the genuine implementation at import time -- otherwise
they would trivially "pass" against the stub while proving nothing.

Both directions are asserted deliberately. Proving a user WITHOUT the
permission gets 403 shows the hole is closed; proving a user WITH it does
NOT get 403 shows the gate is keyed to the right permission rather than
blanket-denying every caller (which would "fix" the vulnerability by
breaking the endpoint).
"""
import uuid
from datetime import datetime, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.middleware.rbac import RequirePermission, _clear_permission_cache
from app.models.auth import UserAccount
from app.models.rbac import (
    TenantPermission,
    TenantRole,
    TenantRolePermission,
    TenantUserRole,
)
from app.models.tenants import Tenant
from app.models.users import UserProfile

pytestmark = pytest.mark.asyncio

_real_require_permission_call = RequirePermission.__call__

_LEGACY_INVENTORY_ACTIONS = ("Read", "Create", "Update", "Delete")


async def _setup_user(db: AsyncSession, *, grant_legacy_inventory: bool):
    """Creates a tenant + user + role. When grant_legacy_inventory is True the
    role is bound to all four ("LegacyInventory", "Items", <action>)
    permissions; otherwise it gets an unrelated permission so the user is a
    genuine authenticated non-privileged user rather than a user with no
    role at all."""
    now = datetime.now(timezone.utc)
    tenant_id, user_id, profile_id, role_id = (uuid.uuid4() for _ in range(4))

    db.add(Tenant(
        id=tenant_id, name="Inv RBAC Corp", slug=f"inv-rbac-{tenant_id.hex[:8]}",
        plan="free", company_info={}, business_settings={}, is_active=True,
        created_at=now, updated_at=now,
    ))
    db.add(UserAccount(
        id=user_id, email=f"{user_id}@test.local", hashed_password="not-a-real-hash",
        is_active=True, created_at=now, updated_at=now,
    ))
    await db.flush()

    db.add(UserProfile(
        id=profile_id, user_id=user_id, tenant_id=tenant_id, first_name="Inv User",
        preferences={}, status="Active", role="member", timezone="UTC", locale="en",
        is_active=True, created_at=now, updated_at=now,
    ))
    # is_admin_bypass deliberately False -- an admin-bypass role would short
    # circuit check_permission and prove nothing about the new decorators.
    db.add(TenantRole(
        id=role_id, tenant_id=tenant_id, name="Inventory Tester", is_system=False,
        hierarchy_level=100, is_admin_bypass=False, created_at=now, updated_at=now,
    ))
    await db.flush()

    if grant_legacy_inventory:
        wanted = [("LegacyInventory", "Items", a) for a in _LEGACY_INVENTORY_ACTIONS]
    else:
        # An unrelated permission: this user IS authenticated and DOES hold a
        # role -- they simply have no inventory rights.
        wanted = [("Audit", "Logs", "Read")]

    for module, feature, action in wanted:
        existing = (await db.execute(
            select(TenantPermission).where(
                TenantPermission.module == module,
                TenantPermission.feature == feature,
                TenantPermission.action == action,
            )
        )).scalar_one_or_none()
        if existing is None:
            existing = TenantPermission(
                id=uuid.uuid4(), module=module, feature=feature, action=action, created_at=now,
            )
            db.add(existing)
            await db.flush()
        db.add(TenantRolePermission(
            id=uuid.uuid4(), role_id=role_id, permission_id=existing.id,
            conditions={}, created_at=now,
        ))

    db.add(TenantUserRole(
        id=uuid.uuid4(), tenant_id=tenant_id, user_id=profile_id, role_id=role_id, created_at=now,
    ))
    await db.flush()
    return tenant_id, user_id


def _routes(item_id: uuid.UUID):
    """All 7 routes on app/api/v1/inventory.py, with a valid create payload
    so a 422 can never be mistaken for (or mask) the 403 under test."""
    return [
        ("GET", "/api/v1/inventory/stats", None),
        ("GET", "/api/v1/inventory", None),
        ("POST", "/api/v1/inventory", {
            "sku": f"RBAC-{uuid.uuid4().hex[:8]}",
            "name": "RBAC Test Item",
            "unit_price": 10.0,
            "attributes": {"template": "Retail", "size": "M", "color": "Blue"},
        }),
        ("GET", f"/api/v1/inventory/{item_id}", None),
        ("PATCH", f"/api/v1/inventory/{item_id}", {"name": "Renamed By Test"}),
        ("PATCH", f"/api/v1/inventory/{item_id}/attributes", {"patch": {"color": "Red"}}),
        ("DELETE", f"/api/v1/inventory/{item_id}", None),
    ]


async def _call(client: AsyncClient, method: str, url: str, body, headers):
    if method == "GET":
        return await client.get(url, headers=headers)
    if method == "POST":
        return await client.post(url, json=body, headers=headers)
    if method == "PATCH":
        return await client.patch(url, json=body, headers=headers)
    return await client.delete(url, headers=headers)


async def test_legacy_inventory_routes_reject_user_without_permission(
    async_client: AsyncClient, db_session: AsyncSession, mock_jwt
):
    """The actual vulnerability: before this fix every one of these returned
    200/201/404 for an ordinary authenticated user, meaning they could read
    and mutate inventory with no permission whatsoever."""
    _clear_permission_cache()
    RequirePermission.__call__ = _real_require_permission_call

    tenant_id, user_id = await _setup_user(db_session, grant_legacy_inventory=False)
    token = mock_jwt(sub=str(user_id), tenant_id=str(tenant_id))
    headers = {"Authorization": f"Bearer {token}", "X-Tenant-ID": str(tenant_id)}

    item_id = uuid.uuid4()
    for method, url, body in _routes(item_id):
        response = await _call(async_client, method, url, body, headers)
        assert response.status_code == 403, (
            f"{method} {url} returned {response.status_code}, expected 403 -- "
            f"a user with no inventory permission must not reach this route. "
            f"Body: {response.text}"
        )


async def test_legacy_inventory_routes_allow_user_with_permission(
    async_client: AsyncClient, db_session: AsyncSession, mock_jwt
):
    """The other half: granting ("LegacyInventory", "Items", <action>) must
    actually let the caller through, proving the routes are gated on that
    specific permission rather than denying everyone."""
    _clear_permission_cache()
    RequirePermission.__call__ = _real_require_permission_call

    tenant_id, user_id = await _setup_user(db_session, grant_legacy_inventory=True)
    token = mock_jwt(sub=str(user_id), tenant_id=str(tenant_id))
    headers = {"Authorization": f"Bearer {token}", "X-Tenant-ID": str(tenant_id)}

    # A random item_id -- the write routes legitimately 404 for a
    # non-existent row. What matters is that they are NOT 403: the caller
    # got past the permission gate and into the handler.
    item_id = uuid.uuid4()
    for method, url, body in _routes(item_id):
        response = await _call(async_client, method, url, body, headers)
        assert response.status_code != 403, (
            f"{method} {url} returned 403 for a user holding "
            f"LegacyInventory:Items -- the gate is denying a permitted caller. "
            f"Body: {response.text}"
        )
