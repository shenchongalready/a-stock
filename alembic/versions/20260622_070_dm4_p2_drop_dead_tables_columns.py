"""DM-4 P2: drop dead/superseded tables and net-dead columns.

Architect-approved DM-4 P2 cleanup (see
docs/audits/domain-model-001-dm4-p2-delete-candidates-20260622.md).

Drops 15 dead/superseded tables (zero application read/write, replaced by
``app_users`` / ``account_*`` / ``ts_*`` / ``event_records`` / ``news_articles``
families) and 17 net-dead columns (8 migration ``legacy_*`` keys + 9 built-but-
unwired fields). Idempotent (IF EXISTS) and reversible (downgrade rebuilds the
empty structures). ``news_articles.raw_object_path`` and the two implicit-PK
columns are intentionally retained; the four migration-infra tables and the two
audit-only PKs are out of scope.

Safety gate: row counts of every table-to-drop are logged first; if any of the
identity/account-bearing critical tables is non-empty the migration aborts
before dropping anything (no partial state).

Revision ID: 20260622_070
Revises: 20260622_069
Create Date: 2026-06-22
"""

from __future__ import annotations

import logging

from alembic import op


revision = "20260622_070"
down_revision = "20260622_069"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

# 15 dead/superseded tables (DM-4 audit §2; architect-approved P2 list).
DROP_TABLES: tuple[str, ...] = (
    "users",
    "api_tokens",
    "broker_accounts",
    "cash_flows",
    "portfolios",
    "daily_quotes",
    "daily_basic",
    "adj_factors",
    "stock_basic",
    "news_events",
    "events",
    "ts_fund_daily",
    "trades",
    "families",
    "event_a_share_impacts",
)

# Safety gate: never silently drop these if they still hold rows (real
# identity / account / cash / trade data). Non-empty => abort, report.
CRITICAL_TABLES: tuple[str, ...] = (
    "users",
    "api_tokens",
    "broker_accounts",
    "cash_flows",
    "portfolios",
    "trades",
)

# Standalone id sequences backing the dropped tables (not table-owned, so a
# bare DROP TABLE leaves them orphaned). Dropped here, recreated on downgrade.
DROP_SEQUENCES: tuple[str, ...] = (
    "api_tokens_id_seq",
    "broker_accounts_id_seq",
    "cash_flows_id_seq",
    "event_a_share_impacts_id_seq",
    "families_id_seq",
    "news_events_id_seq",
    "portfolios_id_seq",
    "trades_id_seq",
    "users_id_seq",
)

# 17 net-dead columns (DM-4 audit §3.2 B-1 + B-2). (table, column, type) — all
# nullable, no default. raw_object_path & B-3 implicit PKs intentionally kept.
DROP_COLUMNS: tuple[tuple[str, str, str], ...] = (
    # B-1 · migration legacy_* de-dup keys
    ("account_cash_flows", "legacy_cash_flow_id", "BIGINT"),
    ("account_positions", "legacy_position_id", "BIGINT"),
    ("account_trades", "legacy_trade_id", "BIGINT"),
    ("app_users", "legacy_user_id", "BIGINT"),
    ("announcement_insights", "legacy_insight_id", "BIGINT"),
    ("event_entities", "legacy_entity_link_id", "BIGINT"),
    ("event_source_links", "legacy_link_id", "BIGINT"),
    ("event_stock_impacts", "legacy_impact_id", "BIGINT"),
    # B-2 · built-but-unwired fields
    ("migration_reconciliation_checks", "source_checksum", "VARCHAR(96)"),
    ("migration_reconciliation_checks", "target_checksum", "VARCHAR(96)"),
    ("account_cash_flows", "import_batch_id", "BIGINT"),
    ("account_positions", "floating_pnl_ratio", "NUMERIC"),
    ("global_entities", "description", "TEXT"),
    ("global_entities", "name_cn", "VARCHAR(240)"),
    ("news_theme_tags", "event_id", "VARCHAR"),
    ("data_sync_progress", "started_at", "TIMESTAMPTZ"),
    ("data_sync_progress", "finished_at", "TIMESTAMPTZ"),
)

# Faithful empty-structure recreation for downgrade (from pg_dump --schema-only
# of the live DB). Inline PK/UNIQUE + IF NOT EXISTS for idempotency.
RECREATE_TABLES: tuple[str, ...] = (
    """CREATE TABLE IF NOT EXISTS public.adj_factors (
        ts_code character varying NOT NULL,
        trade_date date NOT NULL,
        adj_factor numeric(20,8),
        created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        updated_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        PRIMARY KEY (ts_code, trade_date)
    )""",
    """CREATE TABLE IF NOT EXISTS public.api_tokens (
        id bigint DEFAULT nextval('public.api_tokens_id_seq'::regclass) NOT NULL,
        family_id bigint NOT NULL,
        user_id bigint NOT NULL,
        token character varying NOT NULL,
        scope character varying DEFAULT 'OWNER'::character varying NOT NULL,
        label character varying,
        expires_at timestamp without time zone,
        revoked_at timestamp without time zone,
        created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        PRIMARY KEY (id),
        UNIQUE (token)
    )""",
    """CREATE TABLE IF NOT EXISTS public.broker_accounts (
        id bigint DEFAULT nextval('public.broker_accounts_id_seq'::regclass) NOT NULL,
        family_id bigint NOT NULL,
        user_id bigint NOT NULL,
        broker_name character varying NOT NULL,
        account_name character varying NOT NULL,
        account_no_masked character varying,
        currency character varying DEFAULT 'CNY'::character varying NOT NULL,
        status character varying DEFAULT 'ACTIVE'::character varying NOT NULL,
        created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        updated_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        PRIMARY KEY (id)
    )""",
    """CREATE TABLE IF NOT EXISTS public.cash_flows (
        id bigint DEFAULT nextval('public.cash_flows_id_seq'::regclass) NOT NULL,
        family_id bigint NOT NULL,
        user_id bigint NOT NULL,
        account_id bigint,
        portfolio_id bigint,
        flow_type character varying NOT NULL,
        flow_date date NOT NULL,
        amount numeric(20,4) NOT NULL,
        currency character varying DEFAULT 'CNY'::character varying NOT NULL,
        ts_code character varying,
        note character varying,
        created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        updated_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        PRIMARY KEY (id)
    )""",
    """CREATE TABLE IF NOT EXISTS public.daily_basic (
        ts_code character varying NOT NULL,
        trade_date date NOT NULL,
        close numeric(20,4),
        turnover_rate numeric(20,8),
        turnover_rate_f numeric(20,8),
        volume_ratio numeric(20,8),
        pe numeric(20,8),
        pe_ttm numeric(20,8),
        pb numeric(20,8),
        ps numeric(20,8),
        ps_ttm numeric(20,8),
        dv_ratio numeric(20,8),
        dv_ttm numeric(20,8),
        total_share numeric(20,4),
        float_share numeric(20,4),
        free_share numeric(20,4),
        total_mv numeric(20,4),
        circ_mv numeric(20,4),
        created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        updated_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        PRIMARY KEY (ts_code, trade_date)
    )""",
    """CREATE TABLE IF NOT EXISTS public.daily_quotes (
        ts_code character varying NOT NULL,
        trade_date date NOT NULL,
        open numeric(20,4),
        high numeric(20,4),
        low numeric(20,4),
        close numeric(20,4),
        pre_close numeric(20,4),
        change numeric(20,4),
        pct_chg numeric(20,8),
        vol numeric(20,4),
        amount numeric(20,4),
        created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        updated_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        PRIMARY KEY (ts_code, trade_date)
    )""",
    """CREATE TABLE IF NOT EXISTS public.event_a_share_impacts (
        id bigint DEFAULT nextval('public.event_a_share_impacts_id_seq'::regclass) NOT NULL,
        event_id character varying NOT NULL,
        ts_code character varying NOT NULL,
        stock_name character varying,
        impact_direction character varying,
        impact_level character varying,
        impact_path character varying,
        mapping_confidence numeric(4,3),
        final_confidence numeric(4,3),
        market_validation json,
        reasoning character varying,
        risks character varying,
        created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        PRIMARY KEY (id)
    )""",
    """CREATE TABLE IF NOT EXISTS public.events (
        event_id character varying NOT NULL,
        event_title character varying NOT NULL,
        event_type character varying NOT NULL,
        event_level character varying,
        event_region character varying,
        event_time timestamp without time zone,
        event_summary character varying,
        affected_industries json,
        affected_topics json,
        polarity character varying,
        event_confidence numeric(4,3),
        final_confidence numeric(4,3),
        confidence_breakdown json,
        created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        updated_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        PRIMARY KEY (event_id)
    )""",
    """CREATE TABLE IF NOT EXISTS public.families (
        id bigint DEFAULT nextval('public.families_id_seq'::regclass) NOT NULL,
        name character varying NOT NULL,
        description character varying,
        created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        updated_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        PRIMARY KEY (id)
    )""",
    """CREATE TABLE IF NOT EXISTS public.news_events (
        id bigint DEFAULT nextval('public.news_events_id_seq'::regclass) NOT NULL,
        title character varying NOT NULL,
        title_cn character varying,
        title_translated_by character varying,
        summary character varying,
        content character varying,
        source character varying NOT NULL,
        url character varying,
        published_at timestamp without time zone,
        related_ts_codes character varying,
        related_industries character varying,
        sentiment character varying,
        impact_level character varying,
        credibility_score numeric(10,4),
        url_hash character varying,
        news_type character varying DEFAULT 'other'::character varying,
        source_type character varying,
        language character varying,
        country character varying,
        source_confidence numeric(4,3),
        content_hash character varying,
        revision integer DEFAULT 1 NOT NULL,
        source_status character varying DEFAULT 'ACTIVE'::character varying NOT NULL,
        unavailable_at timestamp without time zone,
        retracted_at timestamp without time zone,
        last_changed_at timestamp without time zone,
        created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        updated_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        PRIMARY KEY (id)
    )""",
    """CREATE TABLE IF NOT EXISTS public.portfolios (
        id bigint DEFAULT nextval('public.portfolios_id_seq'::regclass) NOT NULL,
        family_id bigint NOT NULL,
        user_id bigint NOT NULL,
        account_id bigint NOT NULL,
        name character varying NOT NULL,
        strategy character varying,
        benchmark character varying,
        status character varying DEFAULT 'ACTIVE'::character varying NOT NULL,
        created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        updated_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        PRIMARY KEY (id)
    )""",
    """CREATE TABLE IF NOT EXISTS public.stock_basic (
        ts_code character varying NOT NULL,
        symbol character varying,
        name character varying NOT NULL,
        area character varying,
        industry character varying,
        market character varying,
        list_date date,
        status character varying,
        created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        updated_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        PRIMARY KEY (ts_code)
    )""",
    """CREATE TABLE IF NOT EXISTS public.trades (
        id bigint DEFAULT nextval('public.trades_id_seq'::regclass) NOT NULL,
        family_id bigint NOT NULL,
        user_id bigint NOT NULL,
        account_id bigint NOT NULL,
        portfolio_id bigint NOT NULL,
        ts_code character varying NOT NULL,
        stock_name character varying,
        trade_date date NOT NULL,
        trade_time time without time zone,
        side character varying NOT NULL,
        price numeric(20,4) NOT NULL,
        quantity numeric(20,4) NOT NULL,
        amount numeric(20,4) NOT NULL,
        fee numeric(20,4) DEFAULT 0 NOT NULL,
        tax numeric(20,4) DEFAULT 0 NOT NULL,
        reason character varying,
        plan character varying,
        market_context character varying,
        emotion_score integer,
        confidence_score integer,
        source character varying DEFAULT 'MANUAL'::character varying NOT NULL,
        external_id character varying,
        created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        updated_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        PRIMARY KEY (id)
    )""",
    """CREATE TABLE IF NOT EXISTS public.ts_fund_daily (
        ts_code character varying(24) NOT NULL,
        trade_date date NOT NULL,
        open numeric(20,4),
        high numeric(20,4),
        low numeric(20,4),
        close numeric(20,4),
        pct_chg numeric(20,8),
        vol numeric(20,4),
        amount numeric(20,4),
        ingest_batch_id character varying(160),
        PRIMARY KEY (ts_code, trade_date)
    )""",
    """CREATE TABLE IF NOT EXISTS public.users (
        id bigint DEFAULT nextval('public.users_id_seq'::regclass) NOT NULL,
        family_id bigint NOT NULL,
        username character varying NOT NULL,
        display_name character varying,
        role character varying DEFAULT 'OWNER'::character varying NOT NULL,
        email character varying,
        created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        updated_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
        PRIMARY KEY (id),
        UNIQUE (family_id, username)
    )""",
)

RECREATE_INDEXES: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_adj_factors_ts_date ON public.adj_factors USING btree (ts_code, trade_date)",
    "CREATE INDEX IF NOT EXISTS idx_api_tokens_family ON public.api_tokens USING btree (family_id, scope)",
    "CREATE INDEX IF NOT EXISTS idx_broker_accounts_family_user ON public.broker_accounts USING btree (family_id, user_id)",
    "CREATE INDEX IF NOT EXISTS idx_cash_flows_account_date ON public.cash_flows USING btree (account_id, flow_date)",
    "CREATE INDEX IF NOT EXISTS idx_cash_flows_portfolio_date ON public.cash_flows USING btree (portfolio_id, flow_date)",
    "CREATE INDEX IF NOT EXISTS idx_daily_basic_ts_date ON public.daily_basic USING btree (ts_code, trade_date)",
    "CREATE INDEX IF NOT EXISTS idx_daily_quotes_ts_date ON public.daily_quotes USING btree (ts_code, trade_date)",
    "CREATE INDEX IF NOT EXISTS idx_easi_event ON public.event_a_share_impacts USING btree (event_id)",
    "CREATE INDEX IF NOT EXISTS idx_easi_tscode ON public.event_a_share_impacts USING btree (ts_code)",
    "CREATE INDEX IF NOT EXISTS idx_events_time ON public.events USING btree (event_time DESC)",
    "CREATE INDEX IF NOT EXISTS idx_events_type ON public.events USING btree (event_type)",
    "CREATE INDEX IF NOT EXISTS idx_news_events_published_at ON public.news_events USING btree (published_at)",
    "CREATE INDEX IF NOT EXISTS idx_portfolios_account ON public.portfolios USING btree (account_id)",
    "CREATE INDEX IF NOT EXISTS idx_trades_portfolio_date ON public.trades USING btree (portfolio_id, trade_date)",
    "CREATE INDEX IF NOT EXISTS idx_trades_ts_code_date ON public.trades USING btree (ts_code, trade_date)",
    "CREATE INDEX IF NOT EXISTS idx_users_family_id ON public.users USING btree (family_id)",
    "CREATE INDEX IF NOT EXISTS ts_fund_daily_trade_date_idx ON public.ts_fund_daily USING btree (trade_date DESC)",
)


def upgrade() -> None:
    bind = op.get_bind()

    # 1) Log row counts of every table-to-drop, collect critical non-empties.
    nonempty_critical: list[str] = []
    for table in DROP_TABLES:
        exists = bind.exec_driver_sql(f"SELECT to_regclass('public.{table}')").scalar()
        if exists is None:
            logger.info("[DM-4 P2] table %s ABSENT — skip", table)
            continue
        rows = bind.exec_driver_sql(f"SELECT COUNT(*) FROM {table}").scalar()
        logger.info("[DM-4 P2] table %s rows=%s", table, rows)
        if table in CRITICAL_TABLES and rows:
            nonempty_critical.append(f"{table}({rows})")

    # 2) Safety gate — refuse to drop non-empty identity/account/trade tables.
    if nonempty_critical:
        raise RuntimeError(
            "[DM-4 P2] ABORT: critical tables still hold rows, refusing to drop: "
            + ", ".join(nonempty_critical)
            + ". Investigate/migrate the data first, then re-run."
        )

    # 3) Drop the dead/superseded tables (no inbound FK — plain DROP).
    for table in DROP_TABLES:
        op.execute(f"DROP TABLE IF EXISTS public.{table}")

    # 4) Drop the now-orphaned standalone id sequences.
    for seq in DROP_SEQUENCES:
        op.execute(f"DROP SEQUENCE IF EXISTS public.{seq}")

    # 5) Drop net-dead columns from live tables (idempotent).
    for table, column, _type in DROP_COLUMNS:
        op.execute(f"ALTER TABLE IF EXISTS public.{table} DROP COLUMN IF EXISTS {column}")


def downgrade() -> None:
    # Rebuild empty structures (data is not restored — these were dead objects).
    for seq in DROP_SEQUENCES:
        op.execute(f"CREATE SEQUENCE IF NOT EXISTS public.{seq}")
    for ddl in RECREATE_TABLES:
        op.execute(ddl)
    for ddl in RECREATE_INDEXES:
        op.execute(ddl)
    for table, column, col_type in DROP_COLUMNS:
        op.execute(f"ALTER TABLE IF EXISTS public.{table} ADD COLUMN IF NOT EXISTS {column} {col_type}")
