import json
from typing import Any

from pgvector.psycopg import register_vector_async
from psycopg.rows import dict_row
from psycopg.types.json import Json
from psycopg_pool import AsyncConnectionPool

from config import get_settings

_pool: AsyncConnectionPool | None = None


async def _configure(conn) -> None:
    await conn.set_autocommit(True)
    # The extension must exist before the vector type can be registered on
    # this connection. IF NOT EXISTS makes this a no-op after the first time.
    await conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    await register_vector_async(conn)


def get_pool() -> AsyncConnectionPool:
    global _pool
    if _pool is None:
        _pool = AsyncConnectionPool(
            get_settings().database_url,
            min_size=1,
            max_size=10,
            kwargs={"row_factory": dict_row},
            configure=_configure,
            open=False,
        )
    return _pool


async def open_pool() -> None:
    pool = get_pool()
    await pool.open()
    async with pool.connection() as conn:
        await _create_schema(conn)
        from harness import files, store

        for statement in (*store.SCHEMA, *files.SCHEMA):
            await conn.execute(statement)


async def close_pool() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


async def fetch_all(query: str, *args: Any) -> list[dict]:
    async with get_pool().connection() as conn:
        cur = await conn.execute(query, args)
        return await cur.fetchall()


async def fetch_one(query: str, *args: Any) -> dict | None:
    async with get_pool().connection() as conn:
        cur = await conn.execute(query, args)
        return await cur.fetchone()


async def execute(query: str, *args: Any) -> None:
    async with get_pool().connection() as conn:
        await conn.execute(query, args)


def jsonb(value: Any) -> Json:
    return Json(value, dumps=lambda v: json.dumps(v, ensure_ascii=False))


async def _create_schema(conn) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS llm_config (
            user_id TEXT PRIMARY KEY,
            mode TEXT NOT NULL,
            provider TEXT,
            model TEXT,
            base_url TEXT,
            encrypted_key BYTEA,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS runs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id TEXT NOT NULL,
            topic TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            stage TEXT,
            error TEXT,
            report TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS runs_user_idx ON runs (user_id, created_at DESC)"
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS run_events (
            id BIGSERIAL PRIMARY KEY,
            run_id UUID NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
            user_id TEXT NOT NULL,
            stage TEXT NOT NULL,
            type TEXT NOT NULL DEFAULT 'info',
            message TEXT NOT NULL,
            data JSONB,
            ts TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS run_events_run_idx ON run_events (run_id, id)"
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS papers (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            run_id UUID NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
            user_id TEXT NOT NULL,
            source TEXT NOT NULL,
            external_id TEXT,
            title TEXT NOT NULL,
            authors JSONB NOT NULL DEFAULT '[]',
            year INT,
            venue TEXT,
            doi TEXT,
            url TEXT,
            abstract TEXT,
            is_open_access BOOLEAN NOT NULL DEFAULT false,
            oa_pdf_url TEXT,
            full_text_parsed BOOLEAN NOT NULL DEFAULT false,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS papers_user_idx ON papers (user_id, created_at DESC)"
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS chunks (
            id BIGSERIAL PRIMARY KEY,
            paper_id UUID NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
            run_id UUID NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
            user_id TEXT NOT NULL,
            content TEXT NOT NULL,
            embedding vector(384)
        )
        """
    )
    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS chunks_embedding_idx
        ON chunks USING hnsw (embedding vector_cosine_ops)
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS documents (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            run_id UUID REFERENCES runs(id) ON DELETE SET NULL,
            user_id TEXT NOT NULL,
            title TEXT NOT NULL,
            template TEXT NOT NULL DEFAULT 'generic',
            status TEXT NOT NULL DEFAULT 'generating',
            sections JSONB NOT NULL DEFAULT '[]',
            authors JSONB NOT NULL DEFAULT '[]',
            error TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS documents_user_idx ON documents (user_id, created_at DESC)"
    )
    # Library papers can exist without a run (uploads, DOI adds, search adds).
    await conn.execute("ALTER TABLE papers ALTER COLUMN run_id DROP NOT NULL")
    await conn.execute("ALTER TABLE chunks ALTER COLUMN run_id DROP NOT NULL")
    # Fiberarticle AI managed mode: per-user toggle between a max-reasoning
    # model (slow, thorough) and a fast non-reasoning model. Defaults off:
    # the fast model is the zero-friction default.
    await conn.execute(
        "ALTER TABLE llm_config ADD COLUMN IF NOT EXISTS reasoning BOOLEAN NOT NULL DEFAULT false"
    )
    await conn.execute(
        "ALTER TABLE llm_config ALTER COLUMN reasoning SET DEFAULT false"
    )
    await conn.execute(
        "ALTER TABLE papers ADD COLUMN IF NOT EXISTS cited_by_count INT NOT NULL DEFAULT 0"
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS conversations (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id TEXT NOT NULL,
            scope TEXT NOT NULL DEFAULT 'library',
            paper_id UUID REFERENCES papers(id) ON DELETE CASCADE,
            title TEXT NOT NULL DEFAULT 'New conversation',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS chat_messages (
            id BIGSERIAL PRIMARY KEY,
            conversation_id UUID NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            user_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            citations JSONB,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    # ReAct assistant: the reasoning steps behind each assistant reply, shown
    # as a chain of thought in the chat UI.
    await conn.execute(
        "ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS steps JSONB"
    )
    # Per-user preferences: global citation style (any CSL id) and the
    # language Fiberarticle AI writes in.
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_prefs (
            user_id TEXT PRIMARY KEY,
            citation_style TEXT NOT NULL DEFAULT 'apa',
            ai_language TEXT NOT NULL DEFAULT 'en-US',
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    # Journal identity and Scimago rank, denormalized onto papers at insert.
    await conn.execute("ALTER TABLE papers ADD COLUMN IF NOT EXISTS issn TEXT")
    await conn.execute("ALTER TABLE papers ADD COLUMN IF NOT EXISTS quartile TEXT")
    # Research runs double as literature reviews; filters/criteria shape the
    # search and screening stages.
    await conn.execute(
        "ALTER TABLE runs ADD COLUMN IF NOT EXISTS mode TEXT NOT NULL DEFAULT 'research'"
    )
    await conn.execute("ALTER TABLE runs ADD COLUMN IF NOT EXISTS filters JSONB")
    await conn.execute("ALTER TABLE runs ADD COLUMN IF NOT EXISTS criteria TEXT")
    # Pipeline state saved after every completed stage, so a failed run can
    # resume from the stage it died in instead of starting over.
    await conn.execute("ALTER TABLE runs ADD COLUMN IF NOT EXISTS snapshot JSONB")
    # Papers the user attached when creating the run, kept on the row so
    # resume and retry re-seed them instead of silently dropping them.
    await conn.execute(
        "ALTER TABLE runs ADD COLUMN IF NOT EXISTS seed_paper_ids JSONB"
    )
    # Literature review deliverable: the per-paper evidence matrix and the
    # cross-paper synthesis (trends, methods, datasets, gaps, future work).
    await conn.execute("ALTER TABLE runs ADD COLUMN IF NOT EXISTS review JSONB")
    await conn.execute(
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS citation_style TEXT"
    )
    # Scimago SJR journal ranks (seeded by scripts/seed_journal_ranks.py).
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS journal_ranks (
            issn TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            norm_title TEXT NOT NULL,
            sjr REAL,
            best_quartile TEXT,
            h_index INT,
            areas TEXT
        )
        """
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS journal_ranks_title_idx ON journal_ranks (norm_title)"
    )
    # Sidebar history: AI-written one-line titles and ChatGPT-style pinning.
    # runs.title is NULL until the background title task fills it (topic is
    # the fallback); documents already carry an AI title.
    await conn.execute("ALTER TABLE runs ADD COLUMN IF NOT EXISTS title TEXT")
    await conn.execute(
        "ALTER TABLE runs ADD COLUMN IF NOT EXISTS pinned BOOLEAN NOT NULL DEFAULT false"
    )
    await conn.execute(
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS pinned BOOLEAN NOT NULL DEFAULT false"
    )
    await conn.execute(
        "ALTER TABLE conversations ADD COLUMN IF NOT EXISTS pinned BOOLEAN NOT NULL DEFAULT false"
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS extractions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id TEXT NOT NULL,
            name TEXT NOT NULL,
            columns JSONB NOT NULL,
            paper_ids JSONB NOT NULL,
            rows JSONB NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'running',
            error TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    await conn.execute(
        "ALTER TABLE extractions ADD COLUMN IF NOT EXISTS pinned BOOLEAN NOT NULL DEFAULT false"
    )
    # Paid access. "user".access is the switch every feature checks: 'locked'
    # until a plan is paid for (or an admin grant), then 'full'. The column
    # belongs to Better Auth's table, so it is also declared in the web app's
    # Prisma schema; adding it here as well means a fresh database works no
    # matter which side starts first. Guarded, because on a brand new database
    # the "user" table may not exist yet when the API starts, and checked
    # first, because ALTER TABLE locks the table even when there is nothing
    # to add, and every sign-in reads this table.
    await conn.execute(
        """
        DO $$
        BEGIN
            IF to_regclass('public."user"') IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM information_schema.columns
                 WHERE table_schema = 'public'
                   AND table_name = 'user'
                   AND column_name = 'access'
            ) THEN
                ALTER TABLE "user" ADD COLUMN access TEXT NOT NULL DEFAULT 'locked';
            END IF;
        END $$
        """
    )
    # Every attempt to buy, every payment, and every grant or removal by an
    # admin, one row each. Kept when an account is deleted: these are the
    # business's payment records, not the user's content.
    #   status: created (order made, not paid) | paid | failed | refunded
    #           | granted (admin gave access) | revoked (admin took it away)
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS payments (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id TEXT NOT NULL,
            email TEXT,
            sku TEXT NOT NULL DEFAULT 'full_access',
            provider TEXT NOT NULL,
            status TEXT NOT NULL,
            -- In paise. amount is what the buyer is charged: plan_amount (the
            -- plan price) plus fee_amount (Razorpay's fee, which the buyer
            -- pays so the full plan price reaches the account).
            amount INT NOT NULL DEFAULT 0,
            plan_amount INT NOT NULL DEFAULT 0,
            fee_amount INT NOT NULL DEFAULT 0,
            currency TEXT NOT NULL DEFAULT 'INR',
            order_id TEXT UNIQUE,
            payment_id TEXT UNIQUE,
            method TEXT,
            livemode BOOLEAN NOT NULL DEFAULT true,
            note TEXT,
            actor_id TEXT,
            receipt_sent_at TIMESTAMPTZ,
            paid_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS payments_user_idx ON payments (user_id, created_at DESC)"
    )
    # Full access was first priced in US dollars and turned into rupees at the
    # day's exchange rate. It is priced in rupees now, so the dollar columns
    # and the saved rate go. Checked first, like the access column above, so
    # a database that is already clean is not locked for nothing.
    await conn.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM information_schema.columns
                 WHERE table_schema = 'public'
                   AND table_name = 'payments'
                   AND column_name IN ('price_usd', 'fx_rate')
            ) THEN
                ALTER TABLE payments DROP COLUMN IF EXISTS price_usd,
                                     DROP COLUMN IF EXISTS fx_rate;
            END IF;
        END $$
        """
    )
    await conn.execute("DROP TABLE IF EXISTS fx_rates")
    # Which Microsoft Marketplace purchase a payments row belongs to (the
    # SaaS subscription id). Razorpay and admin rows leave it empty.
    await conn.execute("ALTER TABLE payments ADD COLUMN IF NOT EXISTS ref TEXT")
    # Monthly and yearly plans billed by Razorpay, see subscriptions.py. Kept
    # like payments: business records. period_end is the end of the time paid
    # for (empty until the first charge) and is what access depends on.
    #   status: created | authenticated | active | pending (a renewal failed,
    #           Razorpay is retrying) | halted (it gave up) | cancelled |
    #           completed | expired | paused
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS subscriptions (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            email TEXT,
            plan TEXT NOT NULL,
            plan_id TEXT NOT NULL,
            status TEXT NOT NULL,
            amount INT NOT NULL,
            period_start TIMESTAMPTZ,
            period_end TIMESTAMPTZ,
            cancel_wanted BOOLEAN NOT NULL DEFAULT false,
            livemode BOOLEAN NOT NULL DEFAULT true,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS subscriptions_user_idx ON subscriptions (user_id)"
    )
    # Razorpay's plan ids, one per plan and price.
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS razorpay_plans (
            id TEXT PRIMARY KEY,
            plan TEXT NOT NULL,
            amount INT NOT NULL,
            livemode BOOLEAN NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (plan, amount, livemode)
        )
        """
    )
    # Runs a subscriber has started, for the monthly limit. Not counted from
    # the runs table, because deleting a run must not give it back.
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS run_usage (
            id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            user_id TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS run_usage_user_idx ON run_usage (user_id, created_at)"
    )
    # Microsoft Marketplace subscriptions, as Microsoft last described them.
    # One row per SaaS subscription; user_id is the Fiberarticle account it
    # was activated on (empty until the buyer finishes on the landing page,
    # and emptied again if that account is deleted, so the purchase can be
    # activated on a new account). Kept like payments: business records.
    #   status: PendingFulfillmentStart | Subscribed | Suspended | Unsubscribed
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS marketplace_subscriptions (
            id TEXT PRIMARY KEY,
            user_id TEXT,
            offer_id TEXT NOT NULL,
            plan_id TEXT NOT NULL,
            quantity INT,
            status TEXT NOT NULL,
            name TEXT,
            purchaser_email TEXT,
            purchaser_tenant_id TEXT,
            beneficiary_email TEXT,
            beneficiary_tenant_id TEXT,
            term_start TIMESTAMPTZ,
            term_end TIMESTAMPTZ,
            term_unit TEXT,
            auto_renew BOOLEAN,
            is_free_trial BOOLEAN NOT NULL DEFAULT false,
            is_test BOOLEAN NOT NULL DEFAULT false,
            raw JSONB NOT NULL,
            activated_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS marketplace_subscriptions_user_idx"
        " ON marketplace_subscriptions (user_id)"
    )
    # Every webhook call Microsoft makes, by operation id. Microsoft retries
    # a call until it gets a 200, so the same operation can arrive more than
    # once; this is what makes handling it twice a no-op.
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS marketplace_events (
            operation_id TEXT PRIMARY KEY,
            subscription_id TEXT NOT NULL,
            action TEXT NOT NULL,
            status TEXT,
            payload JSONB NOT NULL,
            received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            processed_at TIMESTAMPTZ
        )
        """
    )
