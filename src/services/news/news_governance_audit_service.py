from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from src.infrastructure.postgres import fetch_all
from src.services.data_sync.coverage_read_service import (
    dataset_items_by_table,
    read_materialized_coverage_facts,
    ready_summary,
)
from src.services.data_sync.timescale_reconciliation_service import run_timescale_reconciliation


PUBLIC_RESEARCH_TABLES = (
    "stock_metadata",
    "news_articles",
    "news_stock_links",
    "event_records",
    "event_stock_impacts",
    "announcement_insights",
)

NEWS_OBJECT_TABLES = (
    "object_assets",
    "news_object_refs",
    "user_news_states",
)

NEWS_REPLAY_TABLES = (
    "news_ingest_batches",
    "news_ingest_batch_articles",
    "news_dedup_clusters",
    "news_dedup_cluster_members",
)

AUDIT_TABLES = {*PUBLIC_RESEARCH_TABLES, *NEWS_OBJECT_TABLES, *NEWS_REPLAY_TABLES}


def build_news_governance_audit(*, include_timescale: bool = True) -> dict[str, Any]:
    coverage_facts = read_materialized_coverage_facts()
    table_summaries = _table_summaries(coverage_facts)
    public_tables = [table_summaries[table] for table in PUBLIC_RESEARCH_TABLES]
    object_tables = [table_summaries[table] for table in NEWS_OBJECT_TABLES]
    replay_tables = [table_summaries[table] for table in NEWS_REPLAY_TABLES]
    object_breakdown = _object_breakdown()
    search_summary = _search_summary(coverage_facts)
    replay_summary = _replay_summary(table_summaries)

    duckdb_gate = _duckdb_gate()
    timescale = _timescale_summary(include=include_timescale, coverage_facts=coverage_facts)
    gates = {
        "DB-002D": _gate_status(public_tables, duckdb_gate, required_tables=PUBLIC_RESEARCH_TABLES),
        "DB-002E": _gate_status(object_tables, duckdb_gate, required_tables=("object_assets",)),
        "DB-002F": _timescale_gate_status(timescale, duckdb_gate),
        "NEWS-002C": _gate_status(object_tables, duckdb_gate, required_tables=NEWS_OBJECT_TABLES),
        "NEWS-002D": _gate_status(replay_tables, duckdb_gate, required_tables=NEWS_REPLAY_TABLES),
        "NEWS-002F": _overall_news_gate(public_tables, object_tables, replay_tables, duckdb_gate, timescale),
    }
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "status": "ready" if all(item["status"] == "ready" for item in gates.values()) else "review_required",
        "gates": gates,
        "duckdb_retirement": duckdb_gate,
        "public_research": {
            "tables": public_tables,
            "status": "ready" if all(item["exists"] for item in public_tables) else "missing_tables",
        },
        "object_layer": {
            "tables": object_tables,
            "breakdown": object_breakdown,
        },
        "news_replay_and_search": {
            "tables": replay_tables,
            "replay": replay_summary,
            "search": search_summary,
        },
        "timescale": timescale,
    }


def _table_summaries(coverage_facts: dict[str, Any]) -> dict[str, dict[str, Any]]:
    rows = fetch_all(
        """
        SELECT requested.table_name,
               c.oid IS NOT NULL AS table_exists,
               CASE WHEN c.oid IS NULL THEN NULL ELSE GREATEST(c.reltuples::bigint, 0) END AS estimated_rows
        FROM unnest(CAST(:tables AS text[])) AS requested(table_name)
        LEFT JOIN pg_namespace n ON n.nspname = 'public'
        LEFT JOIN pg_class c ON c.relnamespace = n.oid AND c.relname = requested.table_name
        """,
        {"tables": sorted(AUDIT_TABLES)},
    )
    estimates = {str(row["table_name"]): row for row in rows}
    snapshot_by_table = dataset_items_by_table(coverage_facts)
    result: dict[str, dict[str, Any]] = {}
    for table in sorted(AUDIT_TABLES):
        estimate = estimates.get(table) or {}
        exact = ready_summary(coverage_facts, table)
        snapshot_item = snapshot_by_table.get(table) or {}
        coverage = snapshot_item.get("coverage") or {}
        row_count = exact.get("count") if exact else coverage.get("rows")
        count_mode = "coverage_summary_ready" if exact else "coverage_snapshot" if coverage else "estimated"
        if row_count is None:
            row_count = estimate.get("estimated_rows")
        result[table] = {
            "table": table,
            "exists": bool(estimate.get("table_exists")),
            "rows": int(row_count) if row_count is not None else None,
            "count_mode": count_mode,
        }
    return result


def _object_breakdown() -> dict[str, Any]:
    return {
        "by_type": [],
        "by_backend": [],
        "expired_active_refs": None,
        "status": "unavailable",
        "reason": "no materialized object breakdown; live GET aggregation disabled",
    }


def _search_summary(coverage_facts: dict[str, Any]) -> dict[str, Any]:
    item = dataset_items_by_table(coverage_facts).get("news_articles") or {}
    coverage = item.get("coverage") or {}
    if not coverage.get("table_exists"):
        return {"status": "missing_news_articles"}
    return {
        "status": "degraded",
        "total": coverage.get("rows"),
        "missing_search_vector": None,
        "retracted": None,
        "reason": "live news aggregation disabled; refresh the coverage snapshot for totals",
        "ranking_explanation": "news search returns text/title/summary/link/credibility components for frontend visualization",
    }


def _replay_summary(table_summaries: dict[str, dict[str, Any]]) -> dict[str, Any]:
    if not table_summaries["news_ingest_batches"]["exists"]:
        return {"status": "missing_news_ingest_batches", "recent_batches": []}
    recent = [
        dict(row)
        for row in fetch_all(
            """
            SELECT id, batch_key, source, provider, status, started_at, completed_at,
                   fetched_count, inserted_count, updated_count, skipped_count, error_count
            FROM news_ingest_batches
            ORDER BY started_at DESC, id DESC
            LIMIT 10
            """
        )
    ]
    return {
        "status": "ready",
        "recent_batches": recent,
        "provider_replay": {
            "plan_supported": True,
            "execution_supported": True,
            "endpoint": "POST /admin/news/ingest-batches/{batch_id}/replay",
            "reason": "provider refetch execution is admin-only, explicit, dry-run by default, and clamps replay params before writing a new ingest batch",
        },
    }


def _duckdb_gate() -> dict[str, Any]:
    return {
        "status": "unavailable",
        "physical_file": None,
        "physical_file_exists": None,
        "forbidden_runtime_hits": [],
        "reason": "runtime GET filesystem scan disabled; use offline governance validation",
    }


def _timescale_summary(*, include: bool, coverage_facts: dict[str, Any]) -> dict[str, Any]:
    if not include:
        return {"status": "skipped"}
    try:
        reconciliation = run_timescale_reconciliation(persist=False, coverage_facts=coverage_facts)
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "error": str(exc)}
    return {
        "status": reconciliation.get("status"),
        "status_counts": reconciliation.get("status_counts"),
        "summary": reconciliation.get("summary"),
        "checks": reconciliation.get("checks"),
    }


def _gate_status(
    table_summaries: list[dict[str, Any]],
    duckdb_gate: dict[str, Any],
    *,
    required_tables: tuple[str, ...],
) -> dict[str, Any]:
    existing = {item["table"] for item in table_summaries if item.get("exists")}
    missing = [table for table in required_tables if table not in existing]
    blockers: list[str] = []
    if missing:
        blockers.append(f"missing table(s): {', '.join(missing)}")
    if duckdb_gate.get("status") != "ready":
        blockers.append("duckdb retirement gate is not ready")
    return {
        "status": "ready" if not blockers else "blocked",
        "blockers": blockers,
    }


def _timescale_gate_status(timescale: dict[str, Any], duckdb_gate: dict[str, Any]) -> dict[str, Any]:
    blockers: list[str] = []
    if timescale.get("status") in {"error", "blocked"}:
        blockers.append(f"timescale status={timescale.get('status')}")
    if duckdb_gate.get("status") != "ready":
        blockers.append("duckdb retirement gate is not ready")
    return {
        "status": "ready" if not blockers else "blocked",
        "blockers": blockers,
    }


def _overall_news_gate(
    public_tables: list[dict[str, Any]],
    object_tables: list[dict[str, Any]],
    replay_tables: list[dict[str, Any]],
    duckdb_gate: dict[str, Any],
    timescale: dict[str, Any],
) -> dict[str, Any]:
    blockers: list[str] = []
    for name, tables in (
        ("public", public_tables),
        ("object", object_tables),
        ("replay", replay_tables),
    ):
        missing = [item["table"] for item in tables if not item.get("exists")]
        if missing:
            blockers.append(f"{name} missing table(s): {', '.join(missing)}")
    if duckdb_gate.get("status") != "ready":
        blockers.append("duckdb retirement gate is not ready")
    if timescale.get("status") in {"error", "blocked"}:
        blockers.append(f"timescale status={timescale.get('status')}")
    return {
        "status": "ready" if not blockers else "blocked",
        "blockers": blockers,
    }
