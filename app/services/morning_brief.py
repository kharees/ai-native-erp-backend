"""
app/services/morning_brief.py
================================
Dashboard "Morning Brief" panel: a short, AI-narrated list of the handful
of things a tenant most needs to see today.

Same contract as app/services/universal_intelligence.py and
app/agent/tools/analytics_tools.py: every number/name here comes from a
real SQL query against real tables. The AI provider is asked only to
phrase each already-computed fact as one short, actionable line -- it
never invents a quantity, a vendor name, a days-of-stock estimate, or a
reorder quantity that isn't present in the facts payload passed to it.
That's a deliberate, narrower scope than the layout reference's example
line ("...4 days of stock left. Reorder 300 units from Supreme
Industries.") implies: this system has no per-item vendor linkage, no
consumption-rate history, and no reorder-point field (see
analytics_tools.py's own documented gap), so "days of stock left" and
"reorder N units" and a supplier name are not numbers this system has --
narrating them would be fabrication, exactly what AIProvider's
no-silent-fallback contract and this module's own tests exist to prevent.
The style matches (short, item + concrete real number, one line); the
specific invented figures in that mock-up do not.

Reuses the existing, real-SQL tool handlers from analytics_tools.py
directly (handle_get_low_stock_items, handle_get_outstanding_dues)
instead of re-querying the same tables -- one source of truth for what
"low stock" and "outstanding" mean across the AI chat tools and this
dashboard panel.
"""

from __future__ import annotations

import json
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select

from app.agent.tools.analytics_tools import (
    handle_get_low_stock_items,
    handle_get_outstanding_dues,
)
from app.core.database import db_session
from app.models.universal_customers import UniversalCustomer
from app.models.universal_invoices import UniversalTaxInvoice
from app.services.ai.factory import get_ai_provider

_ISSUED = "ISSUED"

# No reorder-point field exists anywhere in this system (see
# analytics_tools.py's own documented gap) -- these are the same kind of
# unavoidable, documented placeholder thresholds used there, not a design
# choice among real alternatives. CRITICAL is 20% of LOW, echoing the
# "20% of reorder point" framing from the feature spec applied to the one
# threshold this system actually has.
_LOW_STOCK_THRESHOLD = 10
_CRITICAL_STOCK_THRESHOLD = 2
_LOW_STOCK_BRIEF_ITEMS = 3

# A customer's order count this week vs. their trailing-4-week weekly
# average must be at least this ratio, AND this week's count must be at
# least this many orders, to be flagged -- otherwise "1 order this week
# vs. 0.25/week average" reads as a meaningless 4x spike.
_SPIKE_MIN_RATIO = 2.0
_SPIKE_MIN_THIS_WEEK_COUNT = 3

_CACHE_TTL_SECONDS = 300  # "a few minutes" per the feature spec.

_MORNING_BRIEF_SYSTEM_PROMPT = """You are narrating a small business owner's daily priority brief.

You will be given a JSON list of "facts" -- each one already fully computed \
from real data. For each fact, write exactly one short, actionable line \
(similar in tone to: "PVC Pipe 25mm x 6m -- 3 units available (below \
reorder threshold)."). Rules, no exceptions:

- Use ONLY the numbers, names, and dates present in the fact you are \
  narrating. Never estimate, round to a nicer-sounding number, or infer \
  a value that is not explicitly given (e.g. do not invent "days of \
  stock left", a suggested reorder quantity, or a supplier name unless \
  that exact field is present in the fact).
- One line per fact, in the same order as the input list.
- Respond with a JSON array of strings and nothing else -- no markdown \
  fences, no numbering, no extra commentary. The array must have exactly \
  as many elements as the input list."""

_brief_cache: dict[uuid.UUID, tuple[dict[str, Any], float]] = {}


def _cache_get(tenant_id: uuid.UUID) -> dict[str, Any] | None:
    entry = _brief_cache.get(tenant_id)
    if entry is None:
        return None
    value, expires_at = entry
    if expires_at < time.monotonic():
        _brief_cache.pop(tenant_id, None)
        return None
    return value


def _cache_set(tenant_id: uuid.UUID, value: dict[str, Any]) -> None:
    _brief_cache[tenant_id] = (value, time.monotonic() + _CACHE_TTL_SECONDS)


def clear_morning_brief_cache() -> None:
    """Test-only: reset the cache between test runs (same convention as
    app/middleware/rbac.py's _clear_permission_cache)."""
    _brief_cache.clear()


async def _get_customer_order_spike(tenant_id: uuid.UUID) -> dict[str, Any] | None:
    """New lightweight query (not an existing tool): this week's issued-
    invoice count per customer vs. their trailing 4-week average, for
    customers with at least one order in either window. Returns the
    single biggest qualifying spike, or None if none qualifies."""
    now = datetime.now(timezone.utc)
    week_start = now - timedelta(days=7)
    trailing_start = now - timedelta(days=35)

    async with db_session() as db:
        stmt = (
            select(
                UniversalTaxInvoice.customer_id,
                UniversalCustomer.name,
                func.count(UniversalTaxInvoice.id).filter(
                    UniversalTaxInvoice.created_at >= week_start
                ).label("this_week_count"),
                func.count(UniversalTaxInvoice.id).filter(
                    UniversalTaxInvoice.created_at >= trailing_start,
                    UniversalTaxInvoice.created_at < week_start,
                ).label("trailing_4wk_count"),
            )
            .join(UniversalCustomer, UniversalCustomer.id == UniversalTaxInvoice.customer_id)
            .where(
                UniversalTaxInvoice.tenant_id == tenant_id,
                UniversalTaxInvoice.status == _ISSUED,
                UniversalTaxInvoice.created_at >= trailing_start,
            )
            .group_by(UniversalTaxInvoice.customer_id, UniversalCustomer.name)
        )
        rows = (await db.execute(stmt)).all()

    best: dict[str, Any] | None = None
    best_ratio = 0.0
    for r in rows:
        if r.this_week_count < _SPIKE_MIN_THIS_WEEK_COUNT:
            continue
        trailing_weekly_avg = r.trailing_4wk_count / 4.0
        # No prior activity at all in the trailing window but real orders
        # this week is the clearest possible spike -- treat as "infinite"
        # ratio rather than dividing by zero.
        ratio = (r.this_week_count / trailing_weekly_avg) if trailing_weekly_avg > 0 else float("inf")
        if ratio >= _SPIKE_MIN_RATIO and ratio > best_ratio:
            best_ratio = ratio
            best = {
                "customer_id": str(r.customer_id),
                "customer_name": r.name,
                "this_week_order_count": r.this_week_count,
                "trailing_4week_weekly_average": round(trailing_weekly_avg, 2),
            }
    return best


async def _get_expected_po_receipts_today(tenant_id: uuid.UUID) -> list[dict[str, Any]]:
    """Today's expected purchase-order receipts, from the Procurement
    module. Skips this item entirely (returns []) if that module isn't
    importable, per the feature spec's own fallback."""
    try:
        from app.models.finance_phase2 import APVendor
        from app.models.procurement import PurchaseOrder, PurchaseOrderStatus
    except ImportError:
        return []

    today = date.today()
    async with db_session() as db:
        stmt = (
            select(
                PurchaseOrder.id,
                PurchaseOrder.po_number,
                APVendor.name,
            )
            .join(APVendor, APVendor.id == PurchaseOrder.vendor_id)
            .where(
                PurchaseOrder.tenant_id == tenant_id,
                PurchaseOrder.status.in_([PurchaseOrderStatus.SENT, PurchaseOrderStatus.PARTIALLY_RECEIVED]),
                func.date(PurchaseOrder.expected_date) == today,
            )
        )
        rows = (await db.execute(stmt)).all()

    return [
        {"purchase_order_id": str(r.id), "po_number": r.po_number, "vendor_name": r.name}
        for r in rows
    ]


def _pick_top_overdue_invoice(outstanding: dict[str, Any]) -> dict[str, Any] | None:
    """Most overdue first (days_outstanding desc), balance_due as tiebreak
    -- "the largest/most overdue outstanding invoice" read as one combined
    ranking rather than two separate picks."""
    invoices = outstanding.get("invoices") or []
    if not invoices:
        return None
    return max(invoices, key=lambda inv: (inv["days_outstanding"], inv["balance_due"]))


async def _compute_morning_brief(tenant_id: uuid.UUID) -> dict[str, Any]:
    low_stock_result = await handle_get_low_stock_items(tenant_id=tenant_id, threshold=_LOW_STOCK_THRESHOLD)
    low_stock_items = low_stock_result["items"][:_LOW_STOCK_BRIEF_ITEMS]

    outstanding = await handle_get_outstanding_dues(tenant_id=tenant_id)
    top_overdue_invoice = _pick_top_overdue_invoice(outstanding)

    customer_spike = await _get_customer_order_spike(tenant_id)
    expected_receipts_today = await _get_expected_po_receipts_today(tenant_id)

    facts: list[dict[str, Any]] = []
    for item in low_stock_items:
        facts.append({
            "type": "low_stock_item",
            "item_name": item["item_name"],
            "available_quantity": item["available_quantity"],
            "is_critical": item["available_quantity"] <= _CRITICAL_STOCK_THRESHOLD,
        })
    if top_overdue_invoice:
        facts.append({
            "type": "overdue_invoice",
            "customer_name": top_overdue_invoice["customer_name"],
            "invoice_number": top_overdue_invoice["invoice_number"],
            "balance_due": top_overdue_invoice["balance_due"],
            "days_outstanding": top_overdue_invoice["days_outstanding"],
        })
    if customer_spike:
        facts.append({"type": "customer_order_spike", **customer_spike})
    for receipt in expected_receipts_today:
        facts.append({"type": "expected_po_receipt", **receipt})

    narrated_lines: list[str] = []
    if facts:
        provider = get_ai_provider()
        raw = await provider.complete(
            [{"role": "user", "content": f"Facts:\n{json.dumps(facts, default=str)}"}],
            system=_MORNING_BRIEF_SYSTEM_PROMPT,
            max_tokens=512,
            temperature=0.2,
        )
        parsed = json.loads(raw)
        if not isinstance(parsed, list) or len(parsed) != len(facts):
            raise ValueError(
                f"Morning brief AI response must be a JSON array of exactly {len(facts)} strings, got: {raw!r}"
            )
        narrated_lines = [str(line) for line in parsed]

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "low_stock_items": low_stock_items,
        "top_overdue_invoice": top_overdue_invoice,
        "customer_order_spike": customer_spike,
        "expected_po_receipts_today": expected_receipts_today,
        "narrated_lines": narrated_lines,
    }


async def get_morning_brief(tenant_id: uuid.UUID, *, use_cache: bool = True) -> dict[str, Any]:
    """Public entrypoint. Cached per-tenant for _CACHE_TTL_SECONDS -- this
    panel doesn't need to be real-time on every page load, and the AI
    call it makes has real cost. Same single-process, no-cross-instance-
    invalidation limitation as app/middleware/rbac.py's cache (documented
    there); acceptable here for the same reason (short TTL, low stakes if
    briefly stale, no write path that needs to invalidate it early)."""
    if use_cache:
        cached = _cache_get(tenant_id)
        if cached is not None:
            return cached

    result = await _compute_morning_brief(tenant_id)

    if use_cache:
        _cache_set(tenant_id, result)
    return result
