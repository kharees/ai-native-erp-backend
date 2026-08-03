"""
tests/test_auth_middleware.py
=============================
Tests the TenantAuthMiddleware to ensure strict JWT and Tenant Isolation enforcement.
"""

import uuid
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import insert

from app.models.tenants import Tenant
from app.models.users import UserProfile
from app.models.auth import UserAccount

pytestmark = pytest.mark.asyncio

async def setup_tenant_and_user(db: AsyncSession):
    """Helper to bootstrap a valid tenant and user."""
    tenant_id = uuid.uuid4()
    user_id = uuid.uuid4()

    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    await db.execute(
        insert(Tenant).values(id=tenant_id, name="Test Corp", slug="testcorp", plan="free", company_info={}, business_settings={}, is_active=True, created_at=now, updated_at=now)
    )
    await db.execute(
        insert(UserAccount).values(id=user_id, email=f"{user_id}@test.local", hashed_password="not-a-real-hash", is_active=True, created_at=now, updated_at=now)
    )
    await db.execute(
        insert(UserProfile).values(
            id=uuid.uuid4(),
            user_id=user_id,
            tenant_id=tenant_id,
            first_name="Test User", preferences={}, status="Active", role="member", timezone="UTC", locale="en",
            is_active=True, created_at=now, updated_at=now
        )
    )
    await db.commit()
    return tenant_id, user_id

async def test_auth_middleware_missing_header(async_client: AsyncClient):
    """Verify missing X-Tenant-ID and missing Authorization yields 401."""
    response = await async_client.get("/api/v1/users/me")
    assert response.status_code == 401
    assert "Authorization" in response.json().get("detail", "")

async def test_auth_middleware_invalid_jwt(async_client: AsyncClient):
    """Verify invalid JWT format yields 401."""
    headers = {"Authorization": "Bearer badtoken123"}
    response = await async_client.get("/api/v1/users/me", headers=headers)
    assert response.status_code == 401
    assert "Invalid or expired JWT" in response.json().get("detail", "")

async def test_auth_middleware_successful_auth(async_client: AsyncClient, db_session: AsyncSession, mock_jwt):
    """Verify a completely valid token and tenant setup passes middleware."""
    tenant_id, user_id = await setup_tenant_and_user(db_session)
    
    token = mock_jwt(sub=str(user_id), tenant_id=str(tenant_id))
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Tenant-ID": str(tenant_id)
    }
    
    response = await async_client.get("/api/v1/users/me", headers=headers)
    # Even if route returns 404/500, if it passes 401/403, middleware succeeded.
    # Usually users/me would return 200.
    assert response.status_code in [200, 404]

async def test_auth_middleware_tenant_isolation_mismatch(async_client: AsyncClient, db_session: AsyncSession, mock_jwt):
    """Verify a token for Tenant A cannot access Tenant B (X-Tenant-ID mismatch vs DB)."""
    tenant_id, user_id = await setup_tenant_and_user(db_session)
    evil_tenant_id = uuid.uuid4() # Token tries to access this

    token = mock_jwt(sub=str(user_id), tenant_id=str(tenant_id))
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Tenant-ID": str(evil_tenant_id) # Mismatch! The middleware queries UserProfile with evil_tenant_id + user_id, which fails.
    }

    response = await async_client.get("/api/v1/users/me", headers=headers)
    assert response.status_code == 403
    assert "does not match the tenant ID in the JWT" in response.json().get("detail", "")


# ---------------------------------------------------------------------------
# Regression coverage for the "No tenant_id claim found in JWT and no
# X-Tenant-ID header provided" 403 users reported hitting on the Dashboard
# and Audit Log pages.
#
# An earlier investigation traced one occurrence of this to a DATA issue
# (accounts with no matching UserProfile, e.g. stale test fixtures sharing
# this dev database) and, at the time, treated /auth/login silently
# issuing a tenant-less token for such an account as correct, intentional
# behavior -- the account would "succeed" at login and only discover it
# had no tenant on its first real API call.
#
# That turned out to be the wrong call in practice: since virtually every
# page in this app requires a tenant_id, a tenant-less login is unusable
# regardless, and deferring the failure to the first API call just turns
# a clear rejection into a confusing, hard-to-diagnose 403 (or, worse,
# once /auth/refresh was hardened to reject the same condition, an
# infinite login-redirect loop -- log in "successfully", 403 on the first
# call, silently refresh, refresh correctly refuses, get bounced back to
# /login, repeat). Both /auth/login and /auth/refresh now reject this case
# loudly with a 401 at the point of failure instead (see auth.py).
#
# The test below still matters, though, for a narrower reason: the
# middleware itself must still correctly reject ANY token that reaches it
# without a tenant claim, however it got there (e.g. one issued before
# this fix shipped, or a hand-crafted/forged token in another test suite)
# -- defense in depth, not the normal path for a real login anymore.
# ---------------------------------------------------------------------------

async def test_auth_middleware_no_tenant_claim_and_no_header_yields_expected_403(async_client: AsyncClient):
    """A JWT with no app_metadata/user_metadata tenant_id claim at all and
    no X-Tenant-ID header must still 403 with this exact message, no
    matter how such a token came to exist -- a real login/refresh can no
    longer produce one (see auth.py), but the middleware must not rely on
    that and should reject it on its own regardless."""
    from datetime import datetime, timedelta, timezone

    from jose import jwt as jose_jwt

    from app.core.config import settings

    token = jose_jwt.encode(
        {"sub": str(uuid.uuid4()), "exp": datetime.now(timezone.utc) + timedelta(minutes=30)},
        settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM,
    )
    response = await async_client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 403
    assert response.json().get("detail") == "No tenant_id claim found in JWT and no X-Tenant-ID header provided."


async def test_real_login_response_always_yields_a_usable_tenant_id(async_client: AsyncClient, db_session: AsyncSession):
    """End-to-end regression for the actual reported bug: log in for real
    (POST /auth/login, not a hand-built mock_jwt token) against a properly
    provisioned account, then make a protected request using EXACTLY what
    frontend/src/lib/apiClient.ts's request interceptor sends -- the
    real returned access_token as Authorization, and the real returned
    user.tenant_id as X-Tenant-ID. This must never 403 for a provisioned
    account; if it ever does, that's this exact bug recurring."""
    from app.core.security import get_password_hash

    tenant_id, user_id = await setup_tenant_and_user(db_session)
    # setup_tenant_and_user's UserAccount has a placeholder, non-bcrypt
    # hashed_password ("not-a-real-hash") -- fine for the middleware tests
    # above (which build their own JWT and never call /auth/login), but
    # this test needs a real login, so give this user a real password hash.
    from sqlalchemy import update

    from app.models.auth import UserAccount

    real_password = "RegressionTest123!"
    await db_session.execute(
        update(UserAccount).where(UserAccount.id == user_id).values(hashed_password=get_password_hash(real_password))
    )
    # flush, not commit -- see setup_tenant's own comment above in this
    # file / conftest.py for why: this session is bound to the outer
    # transaction async_client's per-request begin_nested() savepoint
    # nests into, and commit() here would end that transaction early.
    await db_session.flush()

    login_response = await async_client.post(
        "/api/v1/auth/login",
        json={"email": f"{user_id}@test.local", "password": real_password},
    )
    assert login_response.status_code == 200
    body = login_response.json()
    returned_tenant_id = body["user"]["tenant_id"]
    assert returned_tenant_id == str(tenant_id)

    access_token = body["access_token"]
    decoded = jose_decode_no_verify(access_token)
    assert decoded.get("app_metadata", {}).get("tenant_id") == str(tenant_id), (
        "login() must always embed app_metadata.tenant_id for a provisioned "
        "user -- apiClient.ts's interceptor and TenantAuthMiddleware's own "
        "JWT-claim fallback both depend on this being present."
    )

    protected_response = await async_client.get(
        "/api/v1/users/me",
        headers={"Authorization": f"Bearer {access_token}", "X-Tenant-ID": returned_tenant_id},
    )
    assert protected_response.status_code in (200, 404)  # never 401/403


def jose_decode_no_verify(token: str) -> dict:
    """Decodes a JWT's payload without verifying its signature -- this
    test only needs to inspect the claims a real login response produced,
    not re-validate them (the middleware itself, exercised by the request
    right after, is the real verification)."""
    from jose import jwt as jose_jwt

    return jose_jwt.get_unverified_claims(token)


async def test_secret_key_rotation_mid_session_yields_clean_401_not_500(
    async_client: AsyncClient, setup_tenant, auth_headers, monkeypatch
):
    """Distinct from test_auth_middleware_invalid_jwt above (a token that
    was NEVER valid) -- this simulates a token that was working normally
    and becomes invalid mid-session because the server's SECRET_KEY was
    rotated. python-jose's jwt.decode() raises JWTError (signature
    verification failure) in exactly the same way for both cases, and
    TenantAuthMiddleware's `except JWTError` handler (app/middleware/
    tenant_auth.py) already turns that into a structured 401 -- this is a
    regression test proving the live-rotation path specifically never
    degrades to a 500 (e.g. via some other, uncaught exception type)."""
    # Sanity: the token is valid before rotation.
    ok_resp = await async_client.get("/api/v1/audit/", headers=auth_headers)
    assert ok_resp.status_code == 200, ok_resp.text

    from app.core.config import settings
    monkeypatch.setattr(settings, "SECRET_KEY", "a-totally-different-rotated-secret-key-value")

    resp = await async_client.get("/api/v1/audit/", headers=auth_headers)
    assert resp.status_code == 401, resp.text
    body = resp.json()
    assert body["error"] == "tenant_authentication_required"
    assert "Invalid or expired JWT" in body["detail"]
