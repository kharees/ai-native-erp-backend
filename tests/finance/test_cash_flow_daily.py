"""
tests/finance/test_cash_flow_daily.py
========================================
Regression coverage for FinanceReportsService.generate_cash_flow_daily()
(GET /finance-reports/cash-flow-daily): daily inflow (cleared customer
payment receipts) and outflow (vendor bill payments) must be summed per
calendar day, zero-filled for days with no activity, and never leak
across tenants. Same db_session fixture + setup_tenant convention as
tests/finance/test_dashboard_summary.py -- generate_cash_flow_daily takes
db as a parameter (unlike app/agent/tools/analytics_tools.py's handlers,
which open their own internal session), so it runs on the same
transaction the fixture opens.
"""
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.finance_phase2 import APPayment, APVendor
from app.models.tenants import Tenant
from app.models.universal_customers import UniversalCustomer
from app.models.universal_payments import UniversalPaymentReceipt
from app.services.finance_reports import finance_reports_service

pytestmark = pytest.mark.asyncio


async def _seed_receipt(db: AsyncSession, tenant_id, customer_id, amount: Decimal, days_ago: int, status: str = "CLEARED"):
    db.add(UniversalPaymentReceipt(
        tenant_id=tenant_id, customer_id=customer_id,
        receipt_number=f"CFD-REC-{uuid.uuid4().hex[:8]}", payment_mode="BANK",
        amount_received=amount, unallocated_amount=Decimal("0.00"), status=status,
        payment_date=datetime.now(timezone.utc) - timedelta(days=days_ago),
    ))


async def _seed_payment(db: AsyncSession, tenant_id, vendor_id, amount: Decimal, days_ago: int):
    db.add(APPayment(
        tenant_id=tenant_id, vendor_id=vendor_id,
        payment_number=f"CFD-PAY-{uuid.uuid4().hex[:8]}", amount=amount,
        payment_mode="BANK_TRANSFER", unallocated_amount=Decimal("0.00"),
        created_at=datetime.now(timezone.utc) - timedelta(days=days_ago),
    ))


async def test_cash_flow_daily_sums_inflow_and_outflow_per_day(db_session: AsyncSession, setup_tenant):
    customer = UniversalCustomer(tenant_id=setup_tenant.id, name="CFD Customer")
    vendor = APVendor(tenant_id=setup_tenant.id, name="CFD Vendor")
    db_session.add_all([customer, vendor])
    await db_session.flush()

    # Day 0 (today): two receipts same day must sum, one payment.
    await _seed_receipt(db_session, setup_tenant.id, customer.id, Decimal("100.00"), days_ago=0)
    await _seed_receipt(db_session, setup_tenant.id, customer.id, Decimal("50.00"), days_ago=0)
    await _seed_payment(db_session, setup_tenant.id, vendor.id, Decimal("30.00"), days_ago=0)
    # Day 5: inflow only.
    await _seed_receipt(db_session, setup_tenant.id, customer.id, Decimal("200.00"), days_ago=5)
    # Outside the 30-day window (35 days ago) -- must not appear.
    await _seed_receipt(db_session, setup_tenant.id, customer.id, Decimal("9999.00"), days_ago=35)
    # A PENDING receipt (not CLEARED) must not count as inflow.
    await _seed_receipt(db_session, setup_tenant.id, customer.id, Decimal("500.00"), days_ago=2, status="PENDING")
    await db_session.flush()

    report = await finance_reports_service.generate_cash_flow_daily(db_session, setup_tenant.id, days=30)

    assert report.days == 30
    assert len(report.points) == 30

    by_date = {p.date: p for p in report.points}
    today = datetime.now(timezone.utc).date()

    assert by_date[today].inflow == Decimal("150.00")
    assert by_date[today].outflow == Decimal("30.00")
    assert by_date[today - timedelta(days=5)].inflow == Decimal("200.00")
    assert by_date[today - timedelta(days=5)].outflow == Decimal("0.00")
    # The PENDING receipt's day must show zero inflow from it (only the
    # CLEARED ones on other days contribute, and none was seeded here).
    assert by_date[today - timedelta(days=2)].inflow == Decimal("0.00")

    # Zero-fill: a day with no seeded activity is a real 0.00, not absent.
    untouched_day = today - timedelta(days=15)
    assert by_date[untouched_day].inflow == Decimal("0.00")
    assert by_date[untouched_day].outflow == Decimal("0.00")


async def test_cash_flow_daily_is_tenant_isolated(db_session: AsyncSession, setup_tenant):
    customer = UniversalCustomer(tenant_id=setup_tenant.id, name="CFD Customer A")
    db_session.add(customer)
    await db_session.flush()
    await _seed_receipt(db_session, setup_tenant.id, customer.id, Decimal("100.00"), days_ago=0)
    await db_session.flush()

    other_tenant = Tenant(name="CFD Other Tenant", slug=f"cfd-other-{uuid.uuid4().hex[:8]}", plan="enterprise")
    db_session.add(other_tenant)
    await db_session.flush()
    await db_session.refresh(other_tenant)

    other_customer = UniversalCustomer(tenant_id=other_tenant.id, name="CFD Customer B")
    db_session.add(other_customer)
    await db_session.flush()
    await _seed_receipt(db_session, other_tenant.id, other_customer.id, Decimal("99999.00"), days_ago=0)
    await db_session.flush()

    report = await finance_reports_service.generate_cash_flow_daily(db_session, setup_tenant.id, days=30)
    today = datetime.now(timezone.utc).date()
    by_date = {p.date: p for p in report.points}
    # Tenant A's total must be exactly its own seeded value -- tenant B's
    # much larger receipt must not have leaked in.
    assert by_date[today].inflow == Decimal("100.00")

    other_report = await finance_reports_service.generate_cash_flow_daily(db_session, other_tenant.id, days=30)
    other_by_date = {p.date: p for p in other_report.points}
    assert other_by_date[today].inflow == Decimal("99999.00")
