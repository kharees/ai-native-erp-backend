"""
app/schemas/organization.py
===========================
Pydantic schemas for Organization Management (Tenant, Branches, Departments, Warehouses).
"""

from typing import Any, Dict, List, Optional
from uuid import UUID
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field

# Base schemas
class TenantBranchBase(BaseModel):
    name: str = Field(..., max_length=255)
    code: str = Field(..., max_length=64)
    address: Dict[str, Any] = Field(default_factory=dict)
    is_active: bool = True

class TenantDepartmentBase(BaseModel):
    name: str = Field(..., max_length=255)
    code: str = Field(..., max_length=64)
    parent_id: Optional[UUID] = None
    is_active: bool = True

class TenantWarehouseBase(BaseModel):
    name: str = Field(..., max_length=255)
    code: str = Field(..., max_length=64)
    branch_id: Optional[UUID] = None
    address: Dict[str, Any] = Field(default_factory=dict)
    is_active: bool = True

# Create schemas
class TenantBranchCreate(TenantBranchBase):
    pass

class TenantDepartmentCreate(TenantDepartmentBase):
    pass

class TenantWarehouseCreate(TenantWarehouseBase):
    pass

# Update schemas
class TenantBranchUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=255)
    code: Optional[str] = Field(None, max_length=64)
    address: Optional[Dict[str, Any]] = None
    is_active: Optional[bool] = None

class TenantDepartmentUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=255)
    code: Optional[str] = Field(None, max_length=64)
    parent_id: Optional[UUID] = None
    is_active: Optional[bool] = None

class TenantWarehouseUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=255)
    code: Optional[str] = Field(None, max_length=64)
    branch_id: Optional[UUID] = None
    address: Optional[Dict[str, Any]] = None
    is_active: Optional[bool] = None

class TenantSettingsUpdate(BaseModel):
    company_info: Optional[Dict[str, Any]] = None
    business_settings: Optional[Dict[str, Any]] = None
    # GST legal-compliance fields -- structured columns on Tenant, not part
    # of company_info. state_code is intentionally NOT accepted here: it's
    # derived server-side from gstin (see endpoints/organization.py), not
    # independently settable, so it can't drift out of sync with the GSTIN.
    gstin: Optional[str] = Field(None, max_length=15)
    legal_name: Optional[str] = Field(None, max_length=255)
    trade_name: Optional[str] = Field(None, max_length=255)
    registration_type: Optional[str] = Field(None, max_length=20)
    composition_scheme: Optional[bool] = None

# Response schemas
class TenantBranchResponse(TenantBranchBase):
    id: UUID
    tenant_id: UUID
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)

class TenantDepartmentResponse(TenantDepartmentBase):
    id: UUID
    tenant_id: UUID
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)

class TenantWarehouseResponse(TenantWarehouseBase):
    id: UUID
    tenant_id: UUID
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)

class TenantResponse(BaseModel):
    id: UUID
    name: str
    slug: str
    plan: str
    is_active: bool
    company_info: Dict[str, Any]
    business_settings: Dict[str, Any]
    gstin: Optional[str] = None
    legal_name: Optional[str] = None
    trade_name: Optional[str] = None
    state_code: Optional[str] = None
    registration_type: str
    composition_scheme: bool
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)

    model_config = ConfigDict(from_attributes=True)
