from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class AIUsageLogOut(BaseModel):
    id: UUID
    tenant_id: UUID
    user_id: UUID | None
    endpoint: str
    provider: str
    model_name: str
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: Decimal = Field(..., max_digits=12, decimal_places=6)
    created_at: datetime
    # protected_namespaces=() -- model_name collides with Pydantic v2's
    # default "model_" protected-namespace warning; it's a real,
    # unambiguous field name here (the LLM model name), not a Pydantic
    # internal, so the warning is silenced rather than renaming the field.
    model_config = ConfigDict(from_attributes=True, protected_namespaces=())


class AIUsageByEndpoint(BaseModel):
    endpoint: str
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: Decimal = Field(..., max_digits=12, decimal_places=6)
    call_count: int


class AIUsageSummary(BaseModel):
    tenant_id: UUID
    start_date: date
    end_date: date
    total_input_tokens: int
    total_output_tokens: int
    total_estimated_cost_usd: Decimal = Field(..., max_digits=12, decimal_places=6)
    total_calls: int
    by_endpoint: list[AIUsageByEndpoint]
