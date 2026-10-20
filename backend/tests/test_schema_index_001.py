from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from src.services.market import market_signal_coverage_service
from src.infrastructure import schema


REPO_ROOT = Path(__file__).resolve().parents[1]


def _schema_table_blocks() -> set[str]:
    return set(
        re.findall(
            r"CREATE TABLE IF NOT EXISTS\s+([A-Za-z_][\w]*)\s*\(",
            schema.CORE_SCHEMA_SQL,
            flags=re.IGNORECASE,
        )
    )


def test_schema_snapshot_role_and_core_tables_stay_in_sync() -> None:
    schema_source = (REPO_ROOT / "src/infrastructure/schema.py").read_text()

    assert "Initialization snapshot only." in schema_source
    assert "Alembic migrations under alembic/versions are the single authority" in schema_source
    assert _schema_table_blocks() == set(schema.CORE_TABLES)


def test_schema_reconciliation_migration_covers_snapshot_compatibility_tables() -> None:
    # Post DM-4 P2 (migration 20260622_070): the legacy compatibility snapshot
    # tables split into those still reconciled by 049 and those intentionally
    # dropped. This test reads both migrations (does not modify them).
    reconciliation = (
        REPO_ROOT / "alembic/versions/20260617_049_schema_snapshot_reconciliation.py"
    ).read_text()
    p2_drop = (
        REPO_ROOT / "alembic/versions/20260622_070_dm4_p2_drop_dead_tables_columns.py"
    ).read_text()

    # Compat tables that survive DM-4 P2 — still recreated by migration 049.
    retained_compat_tables = {"positions", "trade_evidence"}
    for table in retained_compat_tables:
        assert f"CREATE TABLE IF NOT EXISTS {table}" in reconciliation

    # Dead/superseded compat tables dropped by DM-4 P2 (migration 070).
    dropped_compat_tables = {
        "adj_factors",
        "api_tokens",
        "broker_accounts",
        "cash_flows",
        "daily_basic",
        "daily_quotes",
        "event_a_share_impacts",
        "events",
        "families",
        "news_events",
        "portfolios",
        "stock_basic",
        "trades",
        "users",
    }
    assert "DROP TABLE IF EXISTS public." in p2_drop
    for table in dropped_compat_tables:
        assert f'"{table}"' in p2_drop


def test_hot_factor_snapshot_index_is_declared() -> None:
    migration = (REPO_ROOT / "alembic/versions/20260617_050_hot_factor_snapshot_index.py").read_text()

    assert "idx_ts_factor_snapshots_source_date_name_value" in migration
    assert "ON ts_factor_snapshots(source, factor_date, factor_name)" in migration
    assert "INCLUDE (factor_value)" in migration
    assert "WHERE factor_value IS NOT NULL" in migration


def test_timescale_lifecycle_policies_and_cagg_are_declared() -> None:
    migration = (REPO_ROOT / "alembic/versions/20260617_051_timescale_lifecycle_policies.py").read_text()
    service = (REPO_ROOT / "src/services/market/market_signal_coverage_service.py").read_text()

    assert "add_compression_policy" in migration
    assert "add_retention_policy('ts_stock_fund_flow_minutes', INTERVAL '6 months'" in migration
    assert "add_retention_policy('ts_event_returns', INTERVAL '3 years'" in migration
    assert "CREATE MATERIALIZED VIEW IF NOT EXISTS ts_stock_fund_flow_minutes_daily_cagg" in migration
    assert "add_continuous_aggregate_policy" in migration
    assert "ts_stock_fund_flow_minutes_daily_cagg" in service


def test_stock_fund_flow_minutes_rows_by_day_prefers_cagg(monkeypatch) -> None:
    calls: list[str] = []

    def fake_table_exists(table: str) -> bool:
        return table in {"ts_stock_fund_flow_minutes", "ts_stock_fund_flow_minutes_daily_cagg"}

    def fake_fetch_all(sql: str, params: dict[str, object]) -> list[dict[str, object]]:
        calls.append(sql)
        assert "ts_stock_fund_flow_minutes_daily_cagg" in sql
        return [{"trade_date": date(2026, 6, 16), "rows": 240}]

    monkeypatch.setattr(market_signal_coverage_service, "_table_exists", fake_table_exists)
    monkeypatch.setattr(market_signal_coverage_service, "fetch_all", fake_fetch_all)

    rows = market_signal_coverage_service._rows_by_trade_date(
        "ts_stock_fund_flow_minutes",
        "trade_time",
        date(2026, 6, 1),
        date(2026, 6, 17),
    )

    assert rows == {date(2026, 6, 16): 240}
    assert len(calls) == 1
