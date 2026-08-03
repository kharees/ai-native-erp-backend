"""
app/api/v1/endpoints/intelligence.py
====================================
Router for AI Security & Identity Intelligence insights.

/identity/recommendations (fake, hardcoded employee recommendations) and
/audit/natural-language-search (fake, a hardcoded audit narrative) were
removed -- both backed 100% fabricated output with no real logic
underneath (see app/services/ai_intelligence.py's module docstring). The
real routes below are also exposed as tools in
app/agent/tools/security_tools.py for the consolidated orchestrator chat.
"""

from typing import List

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.schemas.intelligence import InactiveUserAlert, SecurityScoreResponse
from app.middleware.tenant_auth import TenantIDDep
from app.middleware.rbac import RequirePermission
from app.services.ai_intelligence import IdentityAnalyzer, SecurityAnalyzer

router = APIRouter()

# ---------------------------------------------------------------------------
# Identity Intelligence
# ---------------------------------------------------------------------------
@router.get("/identity/inactive-users", response_model=List[InactiveUserAlert])
async def get_inactive_users(
    tenant_id: TenantIDDep,
    days: int = 30,
    db: AsyncSession = Depends(get_db),
    _: bool = Depends(RequirePermission(module="RBAC", feature="Roles", action="Read"))
):
    """Detect users who have not logged in recently."""
    return await IdentityAnalyzer.get_inactive_users(db, tenant_id, days)

# ---------------------------------------------------------------------------
# Security Intelligence
# ---------------------------------------------------------------------------
@router.get("/security/risk-scores", response_model=SecurityScoreResponse)
async def get_security_risk_score(
    tenant_id: TenantIDDep,
    db: AsyncSession = Depends(get_db),
    _: bool = Depends(RequirePermission(module="Audit", feature="Logs", action="Read"))
):
    """Calculate the real-time Organization Security Score."""
    return await SecurityAnalyzer.calculate_org_risk_score(db, tenant_id)
