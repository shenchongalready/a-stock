from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text

from src.infrastructure.postgres import fetch_all, session_scope
from src.services.data_sync.coverage_read_service import (
    dataset_items_by_table,
    read_materialized_coverage_facts,
    ready_summary,
)


TIMESCALE_FACTS: list[dict[str, Any]] = [
    {"target": "ts_daily_quotes", "time_column": "trade_date", "entity_column": "ts_code", "mode": "fact"},
    {"target": "ts_daily_basic", "time_column": "trade_date", "entity_column": "ts_code", "mode": "fact"},
    {"target": "ts_adj_factors", "time_column": "trade_date", "entity_column": "ts_code", "mode": "fact"},
    {"target": "ts_stock_fund_flows", "source": None, "time_column": "trade_date", "entity_column": "ts_code", "mode": "fact"},
    {"target": "ts_stock_fund_flow_minutes", "source": None, "time_column": "trade_time", "entity_column": "ts_code", "mode": "fact"},
    {"target": "ts_ths_hot_stocks", "source": None, "time_column": "snapshot_time", "entity_column": "ts_code", "mode": "fact"},
    {"target": "ts_dragon_tiger_details", "source": None, "time_column": "trade_date", "entity_column": "ts_code", "mode": "fact"},
    {"target": "ts_factor_snapshots", "source": None, "time_column": "factor_date", "entity_column": "ts_code", "mode": "derived"},
    {"target": "ts_event_returns", "source": None, "time_column": "event_time", "entity_column": "ts_code", "mode": "derived"},
    {"target": "ts_backtest_runs", "source": None, "time_column": "run_at", "entity_column": "ts_code", "mode": "derived"},
    {"target": "ts_backtest_equity_points", "source": None, "time_column": "point_date", "entity_column": "ts_code", "mode": "derived"},
]


def run_timescale_reconciliation(
    *,
    persist: bool = False,
    target_tables: list[str] | None = None,
    mode: str = "exact",
    coverage_facts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    del persist  # legacy GET parameter is parse-only; read paths never persist audit rows
    facts = _selected_facts(target_tables)
    summary_mode = "lightweight" if str(mode).lower() == "lightweight" else "exact"
    batch_key = f"db002g-timescale-{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}"
    coverage_facts = coverage_facts or read_materialized_coverage_facts()
    checks = [_table_check(fact, mode=summary_mode, coverage_facts=coverage_facts) for fact in facts]
    policies = _policy_summary()
    continuous_aggregates = _continuous_aggregate_summary()
    status_counts: dict[str, int] = {}
    for check in checks:
        status_counts[check["status"]] = status_counts.get(check["status"], 0) + 1
    overall_status = _overall_status(checks)
    return {
        "batch_key": batch_key,
        "status": overall_status,
        "status_counts": status_counts,
        "persisted": False,
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "mode": summary_mode,
        "evidence_mode": "materialized_coverage",
        "checks": checks,
        "policies": policies,
        "continuous_aggregates": continuous_aggregates,
        "summary": {
            "tables": len(checks),
            "target_rows": (
                sum(int(item["target_count"]) for item in checks)
                if all(item.get("target_count") is not None for item in checks)
                else None
            ),
            "policy_count": len(policies),
            "continuous_aggregate_count": len(continuous_aggregates),
            "count_mode": "materialized_coverage",
        },
    }


def _selected_facts(target_tables: list[str] | None) -> list[dict[str, Any]]:
    if not target_tables:
        return TIMESCALE_FACTS
    wanted = {str(table) for table in target_tables}
    known = {str(fact["target"]) for fact in TIMESCALE_FACTS}
    unknown = sorted(wanted - known)
    if unknown:
        raise ValueError(f"unknown Timescale reconciliation table(s): {', '.join(unknown)}")
    return [fact for fact in TIMESCALE_FACTS if str(fact["target"]) in wanted]


def _overall_status(checks: list[dict[str, Any]]) -> str:
    statuses = {item["status"] for item in checks}
    if "missing_target_table" in statuses:
        return "blocked"
    if statuses.intersection({"source_ahead", "empty_target", "unavailable"}):
        return "ready_with_gaps"
    return "ready"


def _table_check(
    fact: dict[str, Any],
    *,
    mode: str,
    coverage_facts: dict[str, Any],
) -> dict[str, Any]:
    target = str(fact["target"])
    target_summary = _materialized_table_summary(target, coverage_facts=coverage_facts)
    status = _table_status(target_summary=target_summary)
    return {
        "source_table": None,
        "target_table": target,
        "mode": fact.get("mode"),
        "source_count": None,
        "target_count": target_summary.get("count"),
        "status": status,
        "details": {
            "target": target_summary,
            "coverage": _coverage_details(target_summary=target_summary),
        },
    }


def _table_status(*, target_summary: dict[str, Any]) -> str:
    if not target_summary.get("available"):
        return "unavailable"
    if not target_summary.get("exists"):
        return "missing_target_table"
    target_count = int(target_summary.get("count") or 0)
    if target_count == 0:
        return "empty_target"
    return "ok"


def _coverage_details(*, target_summary: dict[str, Any]) -> dict[str, Any]:
    target_count = target_summary.get("count")
    return {
        "count": target_count,
        "target_earliest": target_summary.get("earliest"),
        "target_latest": target_summary.get("latest"),
        "distinct_entities": target_summary.get("distinct_entities"),
        "ingest_batches": target_summary.get("ingest_batches"),
    }


def _materialized_table_summary(table: str, *, coverage_facts: dict[str, Any]) -> dict[str, Any]:
    if not coverage_facts.get("available"):
        return {
            "available": False,
            "exists": None,
            "count": None,
            "reason": coverage_facts.get("reason") or "materialized coverage unavailable",
        }
    summary = ready_summary(coverage_facts, table)
    if summary is not None:
        return {
            "available": True,
            "exists": True,
            **summary,
            "ingest_batches": None,
            "count_mode": "coverage_summary_ready",
        }
    item = dataset_items_by_table(coverage_facts).get(table)
    coverage = item.get("coverage") if isinstance(item, dict) else None
    if not isinstance(coverage, dict):
        return {
            "available": False,
            "exists": None,
            "count": None,
            "reason": "materialized dataset coverage unavailable",
        }
    return {
        "available": True,
        "exists": bool(coverage.get("table_exists")),
        "count": coverage.get("rows"),
        "earliest": coverage.get("earliest"),
        "latest": coverage.get("latest"),
        "distinct_entities": coverage.get("entities"),
        "ingest_batches": None,
        "count_mode": "coverage_snapshot",
        "snapshot_status": item.get("status"),
    }


def _policy_summary() -> list[dict[str, Any]]:
    with session_scope() as session:
        exists = session.execute(text("SELECT to_regclass('public.timescale_policy_registry')")).scalar_one_or_none()
        if not exists:
            return []
        rows = session.execute(
            text(
                """
                SELECT policy_key, policy_type, target_name, settings, status, updated_at
                FROM timescale_policy_registry
                ORDER BY policy_key
                """
            )
        ).mappings().all()
    return [dict(row) for row in rows]


def _continuous_aggregate_summary() -> list[dict[str, Any]]:
    return fetch_all(
        """
        SELECT view_name, materialized_only
        FROM timescaledb_information.continuous_aggregates
        ORDER BY view_name
        """
    )
