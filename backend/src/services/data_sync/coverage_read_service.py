"""Bounded, read-only access to the materialized data-coverage facts."""
from __future__ import annotations

import logging
from typing import Any

from src.infrastructure.postgres import fetch_one


_log = logging.getLogger(__name__)


def read_materialized_coverage_facts() -> dict[str, Any]:
    """Read the latest audit snapshot and three READY summaries in one small-table query.

    This helper deliberately has no live-audit fallback.  A missing/non-READY summary is
    represented as unavailable so GET callers never turn a cold cache into a hypertable scan.
    """

    try:
        row = fetch_one(
            """
            WITH snapshot_row AS (
                SELECT snapshot, source_latest_date, generated_at
                FROM data_coverage_snapshots
                WHERE snapshot_scope = 'global' AND query_version = 'v1'
                LIMIT 1
            ),
            states AS (
                SELECT jsonb_object_agg(
                    table_name,
                    jsonb_build_object(
                        'status', status,
                        'updated_at', updated_at,
                        'error', error
                    )
                ) AS value
                FROM data_coverage_summary_state
            ),
            summaries AS (
                SELECT jsonb_object_agg(
                    table_name,
                    jsonb_build_object(
                        'count', row_count,
                        'distinct_entities', entity_count,
                        'earliest', earliest,
                        'latest', latest,
                        'updated_at', updated_at
                    )
                ) AS value
                FROM (
                    SELECT table_name,
                           SUM(row_count)::bigint AS row_count,
                           COUNT(*)::bigint AS entity_count,
                           MIN(earliest) AS earliest,
                           MAX(latest) AS latest,
                           MAX(updated_at) AS updated_at
                    FROM data_coverage_summary
                    GROUP BY table_name
                ) grouped
            )
            SELECT snapshot_row.snapshot,
                   snapshot_row.source_latest_date,
                   snapshot_row.generated_at,
                   COALESCE(states.value, '{}'::jsonb) AS states,
                   COALESCE(summaries.value, '{}'::jsonb) AS summaries
            FROM snapshot_row
            CROSS JOIN states
            CROSS JOIN summaries
            """
        )
    except Exception:  # noqa: BLE001 - a broken/missing summary is an honest degraded read
        _log.warning("materialized coverage facts unavailable", exc_info=True)
        return {"available": False, "reason": "materialized coverage facts unavailable"}
    if not row or not isinstance(row.get("snapshot"), dict):
        return {"available": False, "reason": "data coverage snapshot unavailable"}
    snapshot = dict(row["snapshot"])
    return {
        "available": True,
        "snapshot": snapshot,
        "states": dict(row.get("states") or {}),
        "summaries": dict(row.get("summaries") or {}),
        "generated_at": _json_value(row.get("generated_at")),
        "source_latest_date": _json_value(row.get("source_latest_date")),
    }


def dataset_items_by_table(facts: dict[str, Any]) -> dict[str, dict[str, Any]]:
    snapshot = facts.get("snapshot") if facts.get("available") else None
    items = snapshot.get("datasets") if isinstance(snapshot, dict) else None
    result: dict[str, dict[str, Any]] = {}
    for item in items or []:
        if not isinstance(item, dict):
            continue
        policy = item.get("policy") or {}
        table = str(policy.get("table") or "")
        if table:
            result[table] = item
    return result


def ready_summary(facts: dict[str, Any], table: str) -> dict[str, Any] | None:
    state = (facts.get("states") or {}).get(table) or {}
    summary = (facts.get("summaries") or {}).get(table)
    if str(state.get("status") or "").upper() != "READY" or not isinstance(summary, dict):
        return None
    return {key: _json_value(value) for key, value in summary.items()}


def _json_value(value: Any) -> Any:
    return value.isoformat() if hasattr(value, "isoformat") else value
