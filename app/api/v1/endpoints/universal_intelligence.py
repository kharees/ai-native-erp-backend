from typing import Annotated
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.services.universal_intelligence import UniversalInventoryAnalyzer
from app.schemas import universal_intelligence as schemas
from app.middleware.tenant_auth import TenantIDDep
from app.middleware.rbac import RequirePermission

router = APIRouter()
DBDep = Annotated[AsyncSession, Depends(get_db)]

@router.get("/dashboard", response_model=schemas.InventoryInsightsDashboard, dependencies=[Depends(RequirePermission("UniversalInventory", "Intelligence", "Read"))])
async def get_ai_dashboard(tenant_id: TenantIDDep, db: DBDep):
    """Retrieve full AI Insights, Forecasts, and Recommendations."""
    return await UniversalInventoryAnalyzer.get_dashboard(db, tenant_id)

# /copilot/ask was removed -- superseded by real granular tools in
# app/agent/tools/inventory_tools.py (get_dead_stock_report,
# get_expiring_batches_report, get_demand_forecast), narrated by the
# consolidated orchestrator's own model call instead of this endpoint's
# own separate keyword-routed get_ai_provider() call.
