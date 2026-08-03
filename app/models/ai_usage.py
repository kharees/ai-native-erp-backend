"""
app/models/ai_usage.py
========================
Tracks per-call LLM token usage and estimated USD cost, per tenant. Backs
two things:
  - app/services/ai/usage.py's per-tenant daily budget check (sums today's
    estimated_cost_usd for a tenant before allowing a new AI call).
  - the admin/finance usage-summary endpoint (app/api/v1/endpoints/
    ai_usage.py), which aggregates cost + token counts over a date range.

estimated_cost_usd is exactly that -- an estimate, computed client-side
from the rate table in app/core/config.py (AI_MODEL_RATES_USD_PER_1M_TOKENS)
against the token counts the provider itself reported, not a real billing
figure from the provider's account. Good enough to catch runaway spend
before it becomes a wire-a-large-invoice-sized surprise; not a substitute
for reconciling against OpenAI/Anthropic/Google's own billing console.
"""
import uuid

from sqlalchemy import DateTime, ForeignKey, Integer, Numeric, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import mapped_column

from app.core.database import Base


class AIUsageLog(Base):
    __tablename__ = 'ai_usage_logs'

    id = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    # SET NULL, not CASCADE -- a user account being deleted must not erase
    # the tenant's historical spend record; the row survives as an
    # anonymous entry still counted toward the tenant's totals.
    user_id = mapped_column(UUID(as_uuid=True), ForeignKey("user_accounts.id", ondelete="SET NULL"), nullable=True, index=True)

    # Logical call site, e.g. "agent_chat", "order_capture" -- free-form
    # string, not an enum: new AI-backed endpoints are expected to appear
    # over time and a migration per new endpoint name would be friction
    # for no real benefit (this field is never used in a WHERE against a
    # fixed set, only grouped/displayed).
    endpoint = mapped_column(String(100), nullable=False, index=True)
    provider = mapped_column(String(32), nullable=False)  # "openai" | "anthropic" | "gemini"
    model_name = mapped_column(String(100), nullable=False)

    input_tokens = mapped_column(Integer, nullable=False, default=0)
    output_tokens = mapped_column(Integer, nullable=False, default=0)
    estimated_cost_usd = mapped_column(Numeric(12, 6), nullable=False, default=0)

    created_at = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
