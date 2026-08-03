import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.crud import procurement as crud
from app.middleware.rbac import RequirePermission
from app.middleware.tenant_auth import TenantIDDep, UserIDDep
from app.schemas import procurement as schemas
from app.services import procurement as service

router = APIRouter()
DBDep = Annotated[AsyncSession, Depends(get_db)]
IdempotencyKeyHeader = Annotated[str | None, Header(alias="Idempotency-Key")]


def _not_found(entity: str, id: uuid.UUID) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{entity} '{id}' not found.")


@router.post(
    "/purchase-orders",
    response_model=schemas.PurchaseOrderResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(RequirePermission("Procurement", "PurchaseOrders", "Create"))],
)
async def create_purchase_order(
    payload: schemas.PurchaseOrderCreate, tenant_id: TenantIDDep, user_id: UserIDDep, db: DBDep,
):
    return await service.create_purchase_order(db, tenant_id, user_id, payload)


@router.get(
    "/purchase-orders",
    response_model=schemas.PaginatedResponse[schemas.PurchaseOrderResponse],
    dependencies=[Depends(RequirePermission("Procurement", "PurchaseOrders", "Read"))],
)
async def list_purchase_orders(tenant_id: TenantIDDep, db: DBDep, limit: int = 20, offset: int = 0):
    items, total = await crud.list_purchase_orders(db, tenant_id, limit, offset)
    return {"items": items, "meta": {"total": total, "limit": limit, "offset": offset, "has_more": (offset + len(items)) < total}}


@router.get(
    "/purchase-orders/{id}",
    response_model=schemas.PurchaseOrderResponse,
    dependencies=[Depends(RequirePermission("Procurement", "PurchaseOrders", "Read"))],
)
async def get_purchase_order(id: uuid.UUID, tenant_id: TenantIDDep, db: DBDep):
    po = await crud.get_purchase_order(db, tenant_id, id)
    if po is None:
        raise _not_found("Purchase order", id)
    return po


@router.post(
    "/purchase-orders/{id}/receive",
    response_model=schemas.PurchaseOrderReceiveResponse,
    dependencies=[Depends(RequirePermission("Procurement", "PurchaseOrders", "Receive"))],
)
async def receive_purchase_order(
    id: uuid.UUID, payload: schemas.PurchaseOrderReceiveRequest,
    tenant_id: TenantIDDep, user_id: UserIDDep, db: DBDep,
    idempotency_key: IdempotencyKeyHeader = None,
):
    return await service.receive_purchase_order(db, tenant_id, user_id, id, payload, idempotency_key)


@router.get(
    "/vendors/{vendor_id}",
    response_model=schemas.VendorDetailResponse,
    dependencies=[Depends(RequirePermission("Procurement", "PurchaseOrders", "Read"))],
)
async def get_vendor_detail(vendor_id: uuid.UUID, tenant_id: TenantIDDep, db: DBDep):
    return await service.get_vendor_detail(db, tenant_id, vendor_id)
