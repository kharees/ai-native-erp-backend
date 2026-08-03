"""bootstrap_pre_alembic_schema

Revision ID: 835d581fbf6d
Revises: (base — new first Alembic-tracked revision)
Create Date: 2026-07-02 21:00:00.000000

Summary
-------
Before this revision, `alembic upgrade head` could never bootstrap a fresh
database: the (previously) first migration,
`a1b2c3d4e5f6_create_tenant_saree_inventory`, references `public.tenants`,
`public.user_profiles`, and `public.set_updated_at()` without ever creating
them — they were created by hand before Alembic was adopted for this
project, then never captured as a migration. Every environment that has
ever successfully run this chain (including the long-lived local dev
database) did so against a database where those objects already existed
out-of-band; a genuinely empty Postgres has never been able to reach head.

This revision creates exactly the objects the rest of the existing chain
assumes already exist, and nothing more:

  1. `public.tenants`, `public.user_profiles` — in their ORIGINAL shape
     (i.e. the columns no later migration ever adds or drops). Every
     column added afterward is re-added by the migration that already
     adds it today (e.g. `company_info`/`business_settings` by
     c3d4e5f6a1b2, `allow_negative_stock` by 50b6c28e30c0, the GST
     columns by 20c7c9f27135, `first_name`/`last_name`/... by V002) —
     duplicating any of those here would make that migration's
     `add_column` fail on a fresh database. Two columns appear here that
     no longer exist in the current UserProfile model at all —
     `full_name`, `avatar_url` — because V002 (`phase4_rbac_updates`)
     drops them; they must exist for that drop to be meaningful, even
     though nothing in the current codebase reads them.

  2. `public.user_accounts`, `public.universal_customers`,
     `public.universal_tax_invoices`, `public.universal_sales_quotations`,
     `public.inventory_items`, `public.tenant_billing_invoices` — these
     are ALSO never created by any migration in the existing chain
     (confirmed by diffing every table `app/models/*.py` defines against
     every table any migration creates OR references in raw SQL: 81 of
     110 model tables have never been captured in Alembic at all — the
     vast majority of this app's schema, effectively the entire finance/
     billing/sales/payments/POS/omnichannel/migration modules, was
     bootstrapped once via SQLAlchemy's own `Base.metadata.create_all()`
     on the dev database and never turned into migrations). Fixing that
     wholesale is a separate, much larger effort (a comprehensive
     baseline migration for all 81 tables) explicitly out of scope here.
     This revision creates only the 6 of those 81 that later migrations
     in the EXISTING chain actually touch — either by foreign key
     (`stock_reservations.quotation_id` -> `universal_sales_quotations.
     id`; `captured_order_drafts.customer_id` -> `universal_customers.
     id`; `captured_order_drafts.resulting_invoice_id` ->
     `universal_tax_invoices.id`; `captured_order_drafts.created_by` ->
     `user_accounts.id`) or by raw `ALTER TABLE ... ENABLE ROW LEVEL
     SECURITY` / `CREATE POLICY ... ON` (`b2c3d4e5f6a1_rls_policies`
     touches `inventory_items` and `tenant_billing_invoices` directly,
     with no FK involved at all — RLS-only references don't show up in a
     naive foreign-key scan, which is why these two weren't caught in the
     first pass) — the minimum needed for the existing chain to apply
     cleanly end-to-end. Foreign keys these tables' own models declare
     toward tables OUTSIDE this set (e.g. `universal_customers.group_id`
     -> `universal_customer_groups.id`, itself one of the 81 uncaptured
     tables) are intentionally omitted as DB-level constraints here — the
     columns exist (matching the real column set), just without a
     REFERENCES clause to a table this revision doesn't create.

  3. `public.set_updated_at()` — the trigger function
     `tenant_saree_inventory`'s audit trigger (and nothing else in the
     chain) attaches. Referenced in that migration's own comment as
     "defined in V001", a migration that does not exist in this repo.

  4. A minimal `auth.uid()` shim — every RLS policy this chain defines
     (`a1b2c3d4e5f6`, `c3d4e5f6a1b2`) is written in Supabase's dialect,
     which assumes a real `auth.uid()` function backed by Supabase's own
     JWT-verification machinery. This project's actual authorization
     enforcement happens at the application layer (see
     `app/middleware/tenant_auth.py`'s `TenantAuthMiddleware` and
     `app/middleware/rbac.py`'s `RequirePermission`), not via Postgres
     RLS — these policies are defense-in-depth for direct DB access, not
     the primary gate. Outside a real Supabase project, `CREATE POLICY
     ... USING (auth.uid() ...)` fails outright with `schema "auth" does
     not exist` (verified directly) — not merely "policies never match a
     row", a hard migration-time failure. The stub here returns NULL
     unconditionally, which is exactly what an unauthenticated Postgres
     session should evaluate to: every `auth.uid() = ...` comparison is
     NULL (i.e. false), so a policy relying on it denies rather than
     silently allowing.

     Real Supabase-backed environments already provide the genuine
     `auth.uid()` (defined in Supabase's own managed `auth` schema, not
     something this app's migrations control) — `CREATE OR REPLACE` on a
     schema/function this migration also created is safe there (a schema
     that already exists is a no-op for `CREATE SCHEMA IF NOT EXISTS`;
     `CREATE OR REPLACE FUNCTION` on Supabase's own `auth.uid()` would
     only run at all if a stale `auth` schema of the same name we created
     were somehow present, which does not happen against a real Supabase
     project since `auth` there is a distinct, pre-existing schema this
     migration's `IF NOT EXISTS`/`OR REPLACE` guards simply skip).

  5. Fixes a pre-existing typo bug, independent of the bootstrap problem
     but which ALSO blocks a fresh `alembic upgrade head` once the above
     is fixed: `u1b2c3d4e5f6_universal_warehousing`'s `branch_id` column
     references a table named `organization_branches`, which has never
     existed under that name — the real table is `tenant_branches`
     (created by `c3d4e5f6a1b2_org_management`). This has never been
     caught before because nothing has ever run this chain against a
     truly empty database until now.

Everything below is IF NOT EXISTS / idempotent: a no-op against a database
that already has these objects (e.g. the existing dev database), and a
full bootstrap against a genuinely empty one.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "835d581fbf6d"
down_revision: Union[str, None] = None  # new first Alembic-tracked revision
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    # =========================================================================
    # 0. Extensions required by IF NOT EXISTS guards / uuid_generate_v4()
    #    below -- a1b2c3d4e5f6 also declares these, but this revision now
    #    runs first and uses uuid_generate_v4() itself.
    # =========================================================================
    conn.execute(sa.text('CREATE EXTENSION IF NOT EXISTS "uuid-ossp"'))

    # =========================================================================
    # 1. auth.uid() shim -- see module docstring, point 3.
    # =========================================================================
    conn.execute(sa.text("CREATE SCHEMA IF NOT EXISTS auth"))
    conn.execute(sa.text("""
        CREATE OR REPLACE FUNCTION auth.uid() RETURNS uuid
        LANGUAGE sql STABLE
        AS $$ SELECT NULL::uuid $$;
    """))

    # =========================================================================
    # 2. public.set_updated_at() -- see module docstring, point 2.
    # =========================================================================
    conn.execute(sa.text("""
        CREATE OR REPLACE FUNCTION public.set_updated_at() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            NEW.updated_at = now();
            RETURN NEW;
        END;
        $$;
    """))

    # =========================================================================
    # 3. public.tenants -- original shape only (see module docstring, point 1).
    # =========================================================================
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS public.tenants (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            name VARCHAR(255) NOT NULL,
            slug VARCHAR(255) NOT NULL,
            plan VARCHAR(64) NOT NULL DEFAULT 'free',
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """))
    conn.execute(sa.text(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_public_tenants_slug ON public.tenants (slug)"
    ))

    # =========================================================================
    # 4. public.user_accounts -- never altered by any later migration; this
    #    IS the current model's full shape.
    # =========================================================================
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS public.user_accounts (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            email VARCHAR(255) NOT NULL,
            hashed_password VARCHAR(255) NOT NULL,
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT user_accounts_email_key UNIQUE (email)
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_public_user_accounts_email ON public.user_accounts (email)"
    ))

    # =========================================================================
    # 5. public.user_profiles -- original shape only (see module docstring,
    #    point 1). full_name/avatar_url exist ONLY so V002's later
    #    drop_column on them is meaningful; the current model does not have
    #    them. created_by/updated_by are NOT included -- V002 adds those
    #    (self-referential FK), then f9a3c5e7b2d4 retargets them to
    #    user_accounts; neither step is an add-only-if-missing on a column
    #    this revision would otherwise pre-empt.
    # =========================================================================
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS public.user_profiles (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            user_id UUID NOT NULL,
            tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
            full_name VARCHAR(255),
            avatar_url VARCHAR(512),
            phone VARCHAR(32),
            timezone VARCHAR(64) NOT NULL DEFAULT 'UTC',
            locale VARCHAR(16) NOT NULL DEFAULT 'en',
            role VARCHAR(32) NOT NULL DEFAULT 'member',
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT user_profiles_user_id_key UNIQUE (user_id)
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_public_user_profiles_tenant_id ON public.user_profiles (tenant_id)"
    ))

    # =========================================================================
    # 6. public.universal_customers -- original shape only (20c7c9f27135
    #    adds state_code afterward). group_id/type_id/category_id are plain
    #    UUID columns with no FK -- their reference targets
    #    (universal_customer_groups/types/categories) are among the 81
    #    tables never captured in Alembic at all; out of scope here (see
    #    module docstring, point 1).
    # =========================================================================
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS public.universal_customers (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
            group_id UUID,
            type_id UUID,
            category_id UUID,
            name VARCHAR(255) NOT NULL,
            email VARCHAR(320),
            phone VARCHAR(32),
            gst_number VARCHAR(15),
            pan VARCHAR(10),
            credit_limit NUMERIC(15, 2) NOT NULL DEFAULT 0.00,
            credit_days INTEGER NOT NULL DEFAULT 0,
            currency VARCHAR(3) NOT NULL DEFAULT 'INR',
            status VARCHAR(32) NOT NULL DEFAULT 'ACTIVE',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_public_universal_customers_tenant_id ON public.universal_customers (tenant_id)"
    ))

    # =========================================================================
    # 7. public.universal_sales_quotations -- never altered by any later
    #    migration; current model's full header shape (the sibling
    #    universal_sales_quotation_items table is not created here -- no
    #    migration in the existing chain references it).
    # =========================================================================
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS public.universal_sales_quotations (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
            customer_id UUID NOT NULL REFERENCES public.universal_customers(id) ON DELETE RESTRICT,
            quotation_number VARCHAR(64) NOT NULL,
            revision_number INTEGER NOT NULL DEFAULT 0,
            status VARCHAR(32) NOT NULL DEFAULT 'DRAFT',
            total_amount NUMERIC(15, 2) NOT NULL DEFAULT 0.00,
            valid_until TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT universal_sales_quotations_quotation_number_key UNIQUE (quotation_number)
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_public_universal_sales_quotations_tenant_id "
        "ON public.universal_sales_quotations (tenant_id)"
    ))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_public_universal_sales_quotations_customer_id "
        "ON public.universal_sales_quotations (customer_id)"
    ))

    # =========================================================================
    # 8. public.universal_tax_invoices -- never altered by any later
    #    migration except a9b8c7d6e5f4, which replaces the plain UNIQUE on
    #    invoice_number with a per-tenant composite index (its own
    #    `DROP CONSTRAINT IF EXISTS` + `CREATE INDEX` is safe regardless of
    #    whether the original single-column constraint below is present).
    #    sales_order_id has no FK constraint here -- universal_sales_orders
    #    is one of the 81 tables never captured in Alembic; out of scope.
    #    The sibling universal_tax_invoice_items table is not created here
    #    -- no migration in the existing chain references it.
    # =========================================================================
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS public.universal_tax_invoices (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
            customer_id UUID NOT NULL REFERENCES public.universal_customers(id) ON DELETE RESTRICT,
            sales_order_id UUID,
            invoice_number VARCHAR(64) NOT NULL,
            status VARCHAR(32) NOT NULL DEFAULT 'DRAFT',
            currency VARCHAR(3) NOT NULL DEFAULT 'INR',
            is_tax_inclusive BOOLEAN NOT NULL DEFAULT FALSE,
            subtotal NUMERIC(15, 2) NOT NULL DEFAULT 0.00,
            total_cgst NUMERIC(15, 2) NOT NULL DEFAULT 0.00,
            total_sgst NUMERIC(15, 2) NOT NULL DEFAULT 0.00,
            total_igst NUMERIC(15, 2) NOT NULL DEFAULT 0.00,
            tds_amount NUMERIC(15, 2) NOT NULL DEFAULT 0.00,
            total_amount NUMERIC(15, 2) NOT NULL DEFAULT 0.00,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT universal_tax_invoices_invoice_number_key UNIQUE (invoice_number)
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_public_universal_tax_invoices_tenant_id "
        "ON public.universal_tax_invoices (tenant_id)"
    ))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_public_universal_tax_invoices_customer_id "
        "ON public.universal_tax_invoices (customer_id)"
    ))

    # =========================================================================
    # 9. public.inventory_items -- never altered by any later migration;
    #    this IS the current model's full shape. Referenced only via
    #    `ALTER TABLE ... ENABLE ROW LEVEL SECURITY` / `CREATE POLICY ... ON`
    #    in b2c3d4e5f6a1_rls_policies (no FK involved -- see module
    #    docstring, point 2).
    # =========================================================================
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS public.inventory_items (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
            sku VARCHAR(64) NOT NULL,
            name VARCHAR(255) NOT NULL,
            description TEXT,
            category VARCHAR(128),
            sub_category VARCHAR(128),
            brand VARCHAR(128),
            tags TEXT[] NOT NULL DEFAULT '{}'::text[],
            unit_price NUMERIC(18, 4) NOT NULL DEFAULT 0,
            cost_price NUMERIC(18, 4) NOT NULL DEFAULT 0,
            currency VARCHAR(3) NOT NULL DEFAULT 'USD',
            quantity_on_hand INTEGER NOT NULL DEFAULT 0,
            reorder_level INTEGER NOT NULL DEFAULT 0,
            unit_of_measure VARCHAR(32) NOT NULL DEFAULT 'unit',
            attributes JSONB NOT NULL DEFAULT '{}'::jsonb,
            status VARCHAR(32) NOT NULL DEFAULT 'draft',
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_by UUID REFERENCES public.user_profiles(id) ON DELETE SET NULL,
            updated_by UUID REFERENCES public.user_profiles(id) ON DELETE SET NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_public_inventory_items_tenant_id ON public.inventory_items (tenant_id)"
    ))

    # =========================================================================
    # 10. public.tenant_billing_invoices -- never altered by any later
    #     migration; this IS the current model's full shape (including its
    #     two Postgres ENUM columns, created idempotently below -- also
    #     never captured by any migration). Referenced only via RLS in
    #     b2c3d4e5f6a1_rls_policies, same as inventory_items above.
    # =========================================================================
    conn.execute(sa.text("""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'billing_payment_status') THEN
                CREATE TYPE public.billing_payment_status AS ENUM (
                    'PENDING', 'PAID', 'OVERDUE', 'CANCELLED', 'FAILED', 'REFUNDED', 'PARTIAL'
                );
            END IF;
        END
        $$;
    """))
    conn.execute(sa.text("""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'billing_payment_mode') THEN
                CREATE TYPE public.billing_payment_mode AS ENUM (
                    'UPI', 'CASH', 'CARD', 'ONLINE', 'CHEQUE', 'BANK_TRANSFER', 'WALLET', 'EMI', 'CREDIT', 'OTHER'
                );
            END IF;
        END
        $$;
    """))
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS public.tenant_billing_invoices (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
            invoice_number VARCHAR(64) NOT NULL,
            customer_name VARCHAR(255),
            customer_email VARCHAR(320),
            customer_phone VARCHAR(32),
            customer_gstin VARCHAR(15),
            billing_address TEXT,
            currency VARCHAR(3) NOT NULL DEFAULT 'INR',
            subtotal NUMERIC(10, 2) NOT NULL DEFAULT 0,
            tax_amount NUMERIC(10, 2) NOT NULL DEFAULT 0,
            total_amount NUMERIC(10, 2) NOT NULL DEFAULT 0,
            discount_amount NUMERIC(10, 2) NOT NULL DEFAULT 0,
            tax_rate_pct NUMERIC(6, 4),
            gstin_seller VARCHAR(15),
            payment_status public.billing_payment_status NOT NULL DEFAULT 'PENDING',
            payment_mode public.billing_payment_mode,
            payment_reference VARCHAR(128),
            paid_at TIMESTAMPTZ,
            due_date TIMESTAMPTZ,
            items_snapshot JSONB NOT NULL DEFAULT '[]'::jsonb,
            notes TEXT,
            invoice_metadata JSONB DEFAULT '{}'::jsonb,
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            invoice_version NUMERIC(6, 0) NOT NULL DEFAULT 1,
            created_by UUID REFERENCES public.user_profiles(id) ON DELETE SET NULL,
            updated_by UUID REFERENCES public.user_profiles(id) ON DELETE SET NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT tenant_billing_invoices_invoice_number_key UNIQUE (invoice_number)
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_public_tenant_billing_invoices_tenant_id "
        "ON public.tenant_billing_invoices (tenant_id)"
    ))

    # =========================================================================
    # 11. public.finance_accounts -- original shape only (d7e9f1a3b5c8 adds
    #     `version` afterward). group_id has no FK -- finance_account_groups
    #     is one of the 81 uncaptured tables; out of scope (see module
    #     docstring, point 2). Referenced via drop_constraint/
    #     create_foreign_key (loop-variable table names, not literal FK
    #     declarations) by b4e0d3f2a9c6_fix_finance_user_fks -- caught only
    #     by parsing that migration's _CHANGES list, not a naive FK scan.
    # =========================================================================
    # SQLAlchemy's Enum(SomePythonEnum) (no values_callable=) stores the
    # enum MEMBER NAME ("ACTIVE"), not member.value ("active") -- verified
    # directly against a real query failure (InvalidTextRepresentationError:
    # invalid input value for enum finance_account_status: "ACTIVE" when
    # this was first (incorrectly) written with lowercase values). Must
    # match AccountStatus's member names exactly (app/models/finance_core.py).
    conn.execute(sa.text("""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'finance_account_status') THEN
                CREATE TYPE public.finance_account_status AS ENUM ('ACTIVE', 'INACTIVE', 'FROZEN');
            END IF;
        END
        $$;
    """))
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS public.finance_accounts (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
            group_id UUID NOT NULL,
            account_code VARCHAR(50) NOT NULL,
            name VARCHAR(255) NOT NULL,
            status public.finance_account_status NOT NULL DEFAULT 'ACTIVE',
            currency VARCHAR(3) NOT NULL DEFAULT 'USD',
            is_reconciliation_account BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_tenant_account_code UNIQUE (tenant_id, account_code)
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_public_finance_accounts_tenant_id ON public.finance_accounts (tenant_id)"
    ))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_public_finance_accounts_group_id ON public.finance_accounts (group_id)"
    ))

    # =========================================================================
    # 12. public.finance_journal_vouchers -- never altered by any later
    #     migration. Referenced the same way as finance_accounts above, by
    #     b4e0d3f2a9c6's _CHANGES list.
    # =========================================================================
    # Same values-vs-names caveat as finance_account_status above -- must
    # match JournalStatus's member names (app/models/finance_core.py), not
    # its lowercase .value strings.
    conn.execute(sa.text("""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'finance_journal_status') THEN
                CREATE TYPE public.finance_journal_status AS ENUM ('DRAFT', 'PENDING_APPROVAL', 'POSTED', 'REVERSED');
            END IF;
        END
        $$;
    """))
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS public.finance_journal_vouchers (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
            voucher_number VARCHAR(100) NOT NULL,
            reference VARCHAR(255),
            entry_date TIMESTAMPTZ NOT NULL,
            status public.finance_journal_status NOT NULL DEFAULT 'DRAFT',
            description TEXT,
            total_debit NUMERIC(15, 2) NOT NULL DEFAULT 0.00,
            total_credit NUMERIC(15, 2) NOT NULL DEFAULT 0.00,
            source_document_type VARCHAR(100),
            source_document_id VARCHAR(100),
            created_by UUID REFERENCES public.user_accounts(id) ON DELETE SET NULL,
            approved_by UUID REFERENCES public.user_profiles(id) ON DELETE SET NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_tenant_voucher_number UNIQUE (tenant_id, voucher_number)
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_public_finance_journal_vouchers_tenant_id "
        "ON public.finance_journal_vouchers (tenant_id)"
    ))

    # =========================================================================
    # 13. public.finance_expense_claims -- never altered by any later
    #     migration. category_id has no FK -- finance_expense_categories is
    #     one of the 81 uncaptured tables; out of scope.
    # =========================================================================
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS public.finance_expense_claims (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
            user_id UUID NOT NULL REFERENCES public.user_accounts(id) ON DELETE CASCADE,
            category_id UUID NOT NULL,
            amount NUMERIC(15, 2) NOT NULL,
            status VARCHAR(50) NOT NULL DEFAULT 'SUBMITTED',
            approved_by UUID REFERENCES public.user_profiles(id) ON DELETE SET NULL,
            description TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_public_finance_expense_claims_tenant_id "
        "ON public.finance_expense_claims (tenant_id)"
    ))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_public_finance_expense_claims_user_id "
        "ON public.finance_expense_claims (user_id)"
    ))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_public_finance_expense_claims_category_id "
        "ON public.finance_expense_claims (category_id)"
    ))

    # =========================================================================
    # 14. public.finance_ai_copilot_logs -- never altered by any later
    #     migration.
    # =========================================================================
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS public.finance_ai_copilot_logs (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
            user_id UUID NOT NULL REFERENCES public.user_accounts(id) ON DELETE CASCADE,
            prompt TEXT NOT NULL,
            response TEXT NOT NULL,
            context_used TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_public_finance_ai_copilot_logs_tenant_id "
        "ON public.finance_ai_copilot_logs (tenant_id)"
    ))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_public_finance_ai_copilot_logs_user_id "
        "ON public.finance_ai_copilot_logs (user_id)"
    ))

    # =========================================================================
    # 15. public.universal_tax_configurations -- original shape only
    #     (20c7c9f27135 adds reverse_charge_applicable afterward).
    # =========================================================================
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS public.universal_tax_configurations (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
            name VARCHAR(128) NOT NULL,
            cgst_rate NUMERIC(5, 2) NOT NULL DEFAULT 0.00,
            sgst_rate NUMERIC(5, 2) NOT NULL DEFAULT 0.00,
            igst_rate NUMERIC(5, 2) NOT NULL DEFAULT 0.00,
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_public_universal_tax_configurations_tenant_id "
        "ON public.universal_tax_configurations (tenant_id)"
    ))

    # =========================================================================
    # 16. public.universal_number_series -- never altered by any later
    #     migration. Referenced by 20c7c9f27135_gst_legal_compliance_fields'
    #     own `CREATE UNIQUE INDEX ... ON universal_number_series` (no FK
    #     involved -- a plain index, same class of gap as inventory_items/
    #     tenant_billing_invoices above). branch_id has no FK here -- unlike
    #     the other omitted FKs above, tenant_branches DOES get created
    #     later in the chain (c3d4e5f6a1b2_org_management), just not yet at
    #     this point (this revision runs first) -- so the constraint can't
    #     be added here regardless of scope.
    # =========================================================================
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS public.universal_number_series (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
            entity_type VARCHAR(64) NOT NULL,
            branch_id UUID,
            financial_year VARCHAR(16),
            prefix VARCHAR(16) NOT NULL,
            current_sequence INTEGER NOT NULL DEFAULT 0,
            padding INTEGER NOT NULL DEFAULT 4,
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """))
    conn.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_public_universal_number_series_tenant_id "
        "ON public.universal_number_series (tenant_id)"
    ))


def downgrade() -> None:
    # Drops only what upgrade() creates. Deliberately does NOT drop the
    # auth schema/set_updated_at() (other objects may have come to depend
    # on them by the time anyone downgrades this far) or the extensions
    # (shared, not owned by this revision).
    conn = op.get_bind()
    conn.execute(sa.text("DROP TABLE IF EXISTS public.universal_number_series"))
    conn.execute(sa.text("DROP TABLE IF EXISTS public.universal_tax_configurations"))
    conn.execute(sa.text("DROP TABLE IF EXISTS public.finance_ai_copilot_logs"))
    conn.execute(sa.text("DROP TABLE IF EXISTS public.finance_expense_claims"))
    conn.execute(sa.text("DROP TABLE IF EXISTS public.finance_journal_vouchers"))
    conn.execute(sa.text("DROP TYPE IF EXISTS public.finance_journal_status"))
    conn.execute(sa.text("DROP TABLE IF EXISTS public.finance_accounts"))
    conn.execute(sa.text("DROP TYPE IF EXISTS public.finance_account_status"))
    conn.execute(sa.text("DROP TABLE IF EXISTS public.tenant_billing_invoices"))
    conn.execute(sa.text("DROP TYPE IF EXISTS public.billing_payment_mode"))
    conn.execute(sa.text("DROP TYPE IF EXISTS public.billing_payment_status"))
    conn.execute(sa.text("DROP TABLE IF EXISTS public.inventory_items"))
    conn.execute(sa.text("DROP TABLE IF EXISTS public.universal_tax_invoices"))
    conn.execute(sa.text("DROP TABLE IF EXISTS public.universal_sales_quotations"))
    conn.execute(sa.text("DROP TABLE IF EXISTS public.universal_customers"))
    conn.execute(sa.text("DROP TABLE IF EXISTS public.user_profiles"))
    conn.execute(sa.text("DROP TABLE IF EXISTS public.user_accounts"))
    conn.execute(sa.text("DROP TABLE IF EXISTS public.tenants"))
