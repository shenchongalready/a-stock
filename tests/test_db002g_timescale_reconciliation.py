from __future__ import annotations

import pytest
from sqlalchemy import text

from src.infrastructure.postgres import postgres_health, session_scope
from src.migrations.db002g_timescale_history import migrate_timescale_history
from src.services.data_sync.timescale_migration_audit_service import (
    build_timescale_replay_plan,
    export_timescale_parquet,
    run_timescale_diff_report,
    run_timescale_replay,
)
from src.services.data_sync.timescale_reconciliation_service import run_timescale_reconciliation


LIGHTWEIGHT_TABLES = ["ts_daily_quotes", "ts_daily_basic", "ts_adj_factors", "ts_backtest_runs"]


@pytest.mark.integration
def test_db002g_timescale_reconciliation_reports_and_persists() -> None:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    result = run_timescale_reconciliation(
        persist=False,
        target_tables=LIGHTWEIGHT_TABLES,
        mode="lightweight",
    )
    targets = {row["target_table"] for row in result["checks"]}

    assert result["mode"] == "lightweight"
    assert result["summary"]["tables"] == len(LIGHTWEIGHT_TABLES)
    assert "ts_daily_quotes" in targets
    assert "ts_backtest_runs" in targets
    assert "timescale_policy_registry" not in targets
    assert result["policies"]
    assert any(row["target_name"] == "ts_stock_fund_flow_minute_daily" for row in result["policies"])

    persisted = run_timescale_reconciliation(
        persist=True,
        target_tables=LIGHTWEIGHT_TABLES,
        mode="lightweight",
    )
    try:
        with session_scope() as session:
            count = int(
                session.execute(
                    text("SELECT COUNT(*) FROM migration_reconciliation_checks WHERE batch_key = :batch_key"),
                    {"batch_key": persisted["batch_key"]},
                ).scalar_one()
            )
        assert persisted["persisted"] is True
        assert count == len(persisted["checks"])
    finally:
        with session_scope() as session:
            session.execute(
                text("DELETE FROM migration_reconciliation_checks WHERE batch_key = :batch_key"),
                {"batch_key": persisted["batch_key"]},
            )


def test_db002g_timescale_history_migration_dry_run_counts_source() -> None:
    result = migrate_timescale_history(tables=["adj_factors"], limit=3, dry_run=True)

    assert result["retired"] is True
    assert result["dry_run"] is True
    assert result["tables"] == ["adj_factors"]
    assert result["results"]["adj_factors"]["source_count"] == 0
    assert result["results"]["adj_factors"]["synced"] == 0


@pytest.mark.integration
def test_db002g_diff_report_and_replay_plan_are_auditable() -> None:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    reconciliation = run_timescale_reconciliation(
        persist=False,
        target_tables=LIGHTWEIGHT_TABLES,
        mode="lightweight",
    )
    diff = run_timescale_diff_report(sample_size=3, reconciliation=reconciliation)
    plan = build_timescale_replay_plan(include_ok=True, reconciliation=reconciliation)
    replay = run_timescale_replay(tables=["adj_factors"], limit=2, dry_run=True)

    assert diff["sample_size"] == 3
    assert {row["target_table"] for row in diff["reports"]} >= {"ts_daily_quotes", "ts_daily_basic", "ts_adj_factors"}
    assert plan["summary"]["actions"] >= 3
    assert any(action["target_table"] == "ts_adj_factors" and not action["replay_supported"] for action in plan["actions"])
    assert replay["dry_run"] is True
    assert replay["replay"]["retired"] is True
    assert replay["replay"]["tables"] == ["adj_factors"]
    assert replay["replay"]["synced"] == 0


def test_db002g_timescale_parquet_export_writes_manifest(tmp_path) -> None:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    result = export_timescale_parquet(
        table="ts_adj_factors",
        limit=2,
        chunk_size=1,
        output_root=tmp_path,
    )

    assert result["table"] == "ts_adj_factors"
    assert result["rows"] <= 2
    assert result["manifest_path"].endswith("manifest.json")
    assert len(result["files"]) == result["rows"]
    for file_info in result["files"]:
        assert file_info["path"].endswith(".parquet")
        assert file_info["bytes"] > 0
