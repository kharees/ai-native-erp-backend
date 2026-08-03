from typing import List
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession
import structlog

from app.core.database import get_db
from app.middleware.tenant_auth import get_verified_tenant_id
from app.middleware.rbac import RequirePermission
from app.services.audit import AuditLogger

from app.services.finance_ai_copilot import finance_ai_service
from app.schemas.finance_phase5 import AIFinanceInsightOut

log = structlog.get_logger(__name__)
router = APIRouter()

def get_user_id(request: Request) -> UUID:
    user_id = getattr(request.state, "user_id", None)
    if not user_id:
        raise HTTPException(status_code=401, detail="Missing user context")
    return user_id

# /chat and /scan-fraud were removed -- both called service functions that
# were 100% hardcoded fabricated output (see app/services/
# finance_ai_copilot.py's module comment) with no real logic to preserve.
# Replaced by a real get_finance_insights tool in app/agent/tools/
# finance_tools.py, narrated by the consolidated orchestrator's own model
# call instead of a keyword-matched canned-text generator.

@router.get("/insights", response_model=List[AIFinanceInsightOut], dependencies=[Depends(RequirePermission("Finance", "AICopilot", "Read"))])
async def list_ai_insights(request: Request, skip: int = 0, limit: int = 50, db: AsyncSession = Depends(get_db)):
    """Returns the latest AI insights, fraud alerts, and recommendations"""
    tenant_id = await get_verified_tenant_id(request)
    return await finance_ai_service.get_insights(db, tenant_id=tenant_id, skip=skip, limit=limit)
