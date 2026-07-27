"""Reconcile schema snapshot compatibility tables.

Revision ID: 20260617_049
Revises: 20260617_048
Create Date: 2026-06-17
"""

from __future__ import annotations

from alembic import op


revision = "20260617_049"
down_revision = "20260617_048"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create legacy snapshot tables that were present in schema.py only."""

    op.execute("CREATE SEQUENCE IF NOT EXISTS families_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS families (
            id BIGINT PRIMARY KEY DEFAULT nextval('families_id_seq'),
            name VARCHAR NOT NULL,
            description VARCHAR,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    op.execute("CREATE SEQUENCE IF NOT EXISTS users_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id BIGINT PRIMARY KEY DEFAULT nextval('users_id_seq'),
            family_id BIGINT NOT NULL,
            username VARCHAR NOT NULL,
            display_name VARCHAR,
            role VARCHAR NOT NULL DEFAULT 'OWNER',
            email VARCHAR,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(family_id, username)
        )
        """
    )

    op.execute("CREATE SEQUENCE IF NOT EXISTS broker_accounts_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS broker_accounts (
            id BIGINT PRIMARY KEY DEFAULT nextval('broker_accounts_id_seq'),
            family_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            broker_name VARCHAR NOT NULL,
            account_name VARCHAR NOT NULL,
            account_no_masked VARCHAR,
            currency VARCHAR NOT NULL DEFAULT 'CNY',
            status VARCHAR NOT NULL DEFAULT 'ACTIVE',
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    op.execute("CREATE SEQUENCE IF NOT EXISTS portfolios_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS portfolios (
            id BIGINT PRIMARY KEY DEFAULT nextval('portfolios_id_seq'),
            family_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            account_id BIGINT NOT NULL,
            name VARCHAR NOT NULL,
            strategy VARCHAR,
            benchmark VARCHAR,
            status VARCHAR NOT NULL DEFAULT 'ACTIVE',
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    op.execute("CREATE SEQUENCE IF NOT EXISTS positions_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS positions (
            id BIGINT PRIMARY KEY DEFAULT nextval('positions_id_seq'),
            family_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            account_id BIGINT NOT NULL,
            portfolio_id BIGINT NOT NULL,
            ts_code VARCHAR NOT NULL,
            stock_name VARCHAR,
            quantity DECIMAL(20, 4) NOT NULL DEFAULT 0,
            available_quantity DECIMAL(20, 4) NOT NULL DEFAULT 0,
            avg_cost DECIMAL(20, 4) NOT NULL DEFAULT 0,
            latest_price DECIMAL(20, 4),
            market_value DECIMAL(20, 4),
            floating_pnl DECIMAL(20, 4),
            floating_pnl_ratio DECIMAL(20, 8),
            target_price DECIMAL(20, 4),
            stop_loss_price DECIMAL(20, 4),
            strategy_tags VARCHAR,
            watch_conditions VARCHAR,
            status VARCHAR NOT NULL DEFAULT 'ACTIVE',
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(portfolio_id, ts_code)
        )
        """
    )

    op.execute("CREATE SEQUENCE IF NOT EXISTS trades_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS trades (
            id BIGINT PRIMARY KEY DEFAULT nextval('trades_id_seq'),
            family_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            account_id BIGINT NOT NULL,
            portfolio_id BIGINT NOT NULL,
            ts_code VARCHAR NOT NULL,
            stock_name VARCHAR,
            trade_date DATE NOT NULL,
            trade_time TIME,
            side VARCHAR NOT NULL,
            price DECIMAL(20, 4) NOT NULL,
            quantity DECIMAL(20, 4) NOT NULL,
            amount DECIMAL(20, 4) NOT NULL,
            fee DECIMAL(20, 4) NOT NULL DEFAULT 0,
            tax DECIMAL(20, 4) NOT NULL DEFAULT 0,
            reason VARCHAR,
            plan VARCHAR,
            market_context VARCHAR,
            emotion_score INTEGER,
            confidence_score INTEGER,
            source VARCHAR NOT NULL DEFAULT 'MANUAL',
            external_id VARCHAR,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS daily_quotes (
            ts_code VARCHAR NOT NULL,
            trade_date DATE NOT NULL,
            open DECIMAL(20, 4),
            high DECIMAL(20, 4),
            low DECIMAL(20, 4),
            close DECIMAL(20, 4),
            pre_close DECIMAL(20, 4),
            change DECIMAL(20, 4),
            pct_chg DECIMAL(20, 8),
            vol DECIMAL(20, 4),
            amount DECIMAL(20, 4),
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(ts_code, trade_date)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS daily_basic (
            ts_code VARCHAR NOT NULL,
            trade_date DATE NOT NULL,
            close DECIMAL(20, 4),
            turnover_rate DECIMAL(20, 8),
            turnover_rate_f DECIMAL(20, 8),
            volume_ratio DECIMAL(20, 8),
            pe DECIMAL(20, 8),
            pe_ttm DECIMAL(20, 8),
            pb DECIMAL(20, 8),
            ps DECIMAL(20, 8),
            ps_ttm DECIMAL(20, 8),
            dv_ratio DECIMAL(20, 8),
            dv_ttm DECIMAL(20, 8),
            total_share DECIMAL(20, 4),
            float_share DECIMAL(20, 4),
            free_share DECIMAL(20, 4),
            total_mv DECIMAL(20, 4),
            circ_mv DECIMAL(20, 4),
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(ts_code, trade_date)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS adj_factors (
            ts_code VARCHAR NOT NULL,
            trade_date DATE NOT NULL,
            adj_factor DECIMAL(20, 8),
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(ts_code, trade_date)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS stock_basic (
            ts_code VARCHAR PRIMARY KEY,
            symbol VARCHAR,
            name VARCHAR NOT NULL,
            area VARCHAR,
            industry VARCHAR,
            market VARCHAR,
            list_date DATE,
            status VARCHAR,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    op.execute("CREATE SEQUENCE IF NOT EXISTS news_events_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS news_events (
            id BIGINT PRIMARY KEY DEFAULT nextval('news_events_id_seq'),
            title VARCHAR NOT NULL,
            title_cn VARCHAR,
            title_translated_by VARCHAR,
            summary VARCHAR,
            content VARCHAR,
            source VARCHAR NOT NULL,
            url VARCHAR,
            published_at TIMESTAMP,
            related_ts_codes VARCHAR,
            related_industries VARCHAR,
            sentiment VARCHAR,
            impact_level VARCHAR,
            credibility_score DECIMAL(10, 4),
            url_hash VARCHAR,
            news_type VARCHAR DEFAULT 'other',
            source_type VARCHAR,
            language VARCHAR,
            country VARCHAR,
            source_confidence DECIMAL(4,3),
            content_hash VARCHAR,
            revision INTEGER NOT NULL DEFAULT 1,
            source_status VARCHAR NOT NULL DEFAULT 'ACTIVE',
            unavailable_at TIMESTAMP,
            retracted_at TIMESTAMP,
            last_changed_at TIMESTAMP,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    op.execute("CREATE SEQUENCE IF NOT EXISTS trade_evidence_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS trade_evidence (
            id BIGINT PRIMARY KEY DEFAULT nextval('trade_evidence_id_seq'),
            family_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            trade_id BIGINT,
            batch_id BIGINT,
            evidence_type VARCHAR NOT NULL,
            file_path VARCHAR,
            ocr_text VARCHAR,
            confidence_score DECIMAL(10, 4),
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    op.execute("CREATE SEQUENCE IF NOT EXISTS cash_flows_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS cash_flows (
            id BIGINT PRIMARY KEY DEFAULT nextval('cash_flows_id_seq'),
            family_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            account_id BIGINT,
            portfolio_id BIGINT,
            flow_type VARCHAR NOT NULL,
            flow_date DATE NOT NULL,
            amount DECIMAL(20, 4) NOT NULL,
            currency VARCHAR NOT NULL DEFAULT 'CNY',
            ts_code VARCHAR,
            note VARCHAR,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    op.execute("CREATE SEQUENCE IF NOT EXISTS api_tokens_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS api_tokens (
            id BIGINT PRIMARY KEY DEFAULT nextval('api_tokens_id_seq'),
            family_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            token VARCHAR NOT NULL UNIQUE,
            scope VARCHAR NOT NULL DEFAULT 'OWNER',
            label VARCHAR,
            expires_at TIMESTAMP,
            revoked_at TIMESTAMP,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS events (
            event_id VARCHAR PRIMARY KEY,
            event_title VARCHAR NOT NULL,
            event_type VARCHAR NOT NULL,
            event_level VARCHAR,
            event_region VARCHAR,
            event_time TIMESTAMP,
            event_summary VARCHAR,
            affected_industries JSON,
            affected_topics JSON,
            polarity VARCHAR,
            event_confidence DECIMAL(4,3),
            final_confidence DECIMAL(4,3),
            confidence_breakdown JSON,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    op.execute("CREATE SEQUENCE IF NOT EXISTS event_a_share_impacts_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS event_a_share_impacts (
            id BIGINT PRIMARY KEY DEFAULT nextval('event_a_share_impacts_id_seq'),
            event_id VARCHAR NOT NULL,
            ts_code VARCHAR NOT NULL,
            stock_name VARCHAR,
            impact_direction VARCHAR,
            impact_level VARCHAR,
            impact_path VARCHAR,
            mapping_confidence DECIMAL(4,3),
            final_confidence DECIMAL(4,3),
            market_validation JSON,
            reasoning VARCHAR,
            risks VARCHAR,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    op.execute("CREATE INDEX IF NOT EXISTS idx_users_family_id ON users(family_id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_broker_accounts_family_user ON broker_accounts(family_id, user_id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_portfolios_account ON portfolios(account_id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_positions_portfolio ON positions(portfolio_id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_positions_ts_code ON positions(ts_code)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_trades_portfolio_date ON trades(portfolio_id, trade_date)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_trades_ts_code_date ON trades(ts_code, trade_date)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_daily_quotes_ts_date ON daily_quotes(ts_code, trade_date)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_daily_basic_ts_date ON daily_basic(ts_code, trade_date)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_adj_factors_ts_date ON adj_factors(ts_code, trade_date)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_news_events_published_at ON news_events(published_at)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_trade_evidence_trade ON trade_evidence(trade_id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_cash_flows_account_date ON cash_flows(account_id, flow_date)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_cash_flows_portfolio_date ON cash_flows(portfolio_id, flow_date)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_api_tokens_family ON api_tokens(family_id, scope)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_events_time ON events(event_time DESC)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_events_type ON events(event_type)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_easi_event ON event_a_share_impacts(event_id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_easi_tscode ON event_a_share_impacts(ts_code)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_easi_tscode")
    op.execute("DROP INDEX IF EXISTS idx_easi_event")
    op.execute("DROP INDEX IF EXISTS idx_events_type")
    op.execute("DROP INDEX IF EXISTS idx_events_time")
    op.execute("DROP INDEX IF EXISTS idx_api_tokens_family")
    op.execute("DROP INDEX IF EXISTS idx_cash_flows_portfolio_date")
    op.execute("DROP INDEX IF EXISTS idx_cash_flows_account_date")
    op.execute("DROP INDEX IF EXISTS idx_trade_evidence_trade")
    op.execute("DROP INDEX IF EXISTS idx_news_events_published_at")
    op.execute("DROP INDEX IF EXISTS idx_adj_factors_ts_date")
    op.execute("DROP INDEX IF EXISTS idx_daily_basic_ts_date")
    op.execute("DROP INDEX IF EXISTS idx_daily_quotes_ts_date")
    op.execute("DROP INDEX IF EXISTS idx_trades_ts_code_date")
    op.execute("DROP INDEX IF EXISTS idx_trades_portfolio_date")
    op.execute("DROP INDEX IF EXISTS idx_positions_ts_code")
    op.execute("DROP INDEX IF EXISTS idx_positions_portfolio")
    op.execute("DROP INDEX IF EXISTS idx_portfolios_account")
    op.execute("DROP INDEX IF EXISTS idx_broker_accounts_family_user")
    op.execute("DROP INDEX IF EXISTS idx_users_family_id")

    op.execute("DROP TABLE IF EXISTS event_a_share_impacts")
    op.execute("DROP SEQUENCE IF EXISTS event_a_share_impacts_id_seq")
    op.execute("DROP TABLE IF EXISTS events")
    op.execute("DROP TABLE IF EXISTS api_tokens")
    op.execute("DROP SEQUENCE IF EXISTS api_tokens_id_seq")
    op.execute("DROP TABLE IF EXISTS cash_flows")
    op.execute("DROP SEQUENCE IF EXISTS cash_flows_id_seq")
    op.execute("DROP TABLE IF EXISTS trade_evidence")
    op.execute("DROP SEQUENCE IF EXISTS trade_evidence_id_seq")
    op.execute("DROP TABLE IF EXISTS news_events")
    op.execute("DROP SEQUENCE IF EXISTS news_events_id_seq")
    op.execute("DROP TABLE IF EXISTS stock_basic")
    op.execute("DROP TABLE IF EXISTS adj_factors")
    op.execute("DROP TABLE IF EXISTS daily_basic")
    op.execute("DROP TABLE IF EXISTS daily_quotes")
    op.execute("DROP TABLE IF EXISTS trades")
    op.execute("DROP SEQUENCE IF EXISTS trades_id_seq")
    op.execute("DROP TABLE IF EXISTS positions")
    op.execute("DROP SEQUENCE IF EXISTS positions_id_seq")
    op.execute("DROP TABLE IF EXISTS portfolios")
    op.execute("DROP SEQUENCE IF EXISTS portfolios_id_seq")
    op.execute("DROP TABLE IF EXISTS broker_accounts")
    op.execute("DROP SEQUENCE IF EXISTS broker_accounts_id_seq")
    op.execute("DROP TABLE IF EXISTS users")
    op.execute("DROP SEQUENCE IF EXISTS users_id_seq")
    op.execute("DROP TABLE IF EXISTS families")
    op.execute("DROP SEQUENCE IF EXISTS families_id_seq")
