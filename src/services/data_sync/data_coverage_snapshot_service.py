from __future__ import annotations

import json
from datetime import date, datetime, timezone
from typing import Any, Callable

from src.infrastructure.cache import cache_key, get_json as cache_get_json, get_or_set_json, set_json
from src.infrastructure.postgres import execute, fetch_one, fetch_val
from src.services.data_sync.data_quality_gate_service import assess_required_datasets
from src.services.data_sync.data_sync_strategy_service import build_data_sync_strategy_audit


DATA_COVERAGE_SNAPSHOT_SCOPE = "global"
DATA_COVERAGE_QUERY_VERSION = "v1"
DATA_COVERAGE_REDIS_TTL_SECONDS = 60


def get_data_coverage_snapshot(*, force_refresh: bool = False) -> dict[str, Any]:
    if force_refresh:
        return refresh_data_coverage_snapshot()
    return get_or_set_json(
        _redis_key(),
        lambda: _load_snapshot() or refresh_data_coverage_snapshot(),
        ttl_seconds=DATA_COVERAGE_REDIS_TTL_SECONDS,
    )


def peek_data_coverage_snapshot() -> dict[str, Any] | None:
    """OPS-PERF ①:只读现成 snapshot(Redis → 表·23.8ms 实证)——**绝不触发** 27.6s 精确
    审计重算(get_data_coverage_snapshot 冷径会同步 refresh=首屏不可用);无 snapshot 返 None
    (调用方诚实提示手动刷新·刷新走 data.coverage_snapshot 异步 task)。"""
    read = cache_get_json(_redis_key())
    if read.hit and isinstance(read.value, dict):
        return read.value
    return _load_snapshot()


def refresh_data_coverage_snapshot(
    *, checkpoint: Callable[[str], None] | None = None
) -> dict[str, Any]:
    audit = build_data_sync_strategy_audit()
    source_latest = _parse_date((audit.get("history_baseline") or {}).get("latest_date"))
    datasets = audit.get("datasets") or []
    gate = _data_coverage_quality_gate(as_of=source_latest or date.today())
    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_latest_date": source_latest.isoformat() if source_latest else None,
        "query_version": DATA_COVERAGE_QUERY_VERSION,
        "snapshot_scope": DATA_COVERAGE_SNAPSHOT_SCOPE,
        "status": gate["status"],
        "grade": gate["grade"],
        "policy_count": int(audit.get("policy_count") or 0),
        "status_counts": audit.get("status_counts") or {},
        "action_counts": audit.get("action_counts") or {},
        "history_baseline": audit.get("history_baseline") or {},
        "datasets": datasets,
        "data_quality": gate,
        "coverage_issues": _coverage_issue_summary(datasets),
    }
    if checkpoint is not None:
        checkpoint("research_snapshot.coverage.before_persist")
    _save_snapshot(result, source_latest_date=source_latest)
    response = {
        **result,
        "query_mode": "data_coverage_live_audit",
        "snapshot": {
            "snapshot_hit": False,
            "scope": DATA_COVERAGE_SNAPSHOT_SCOPE,
            "query_version": DATA_COVERAGE_QUERY_VERSION,
            "generated_at": result["generated_at"],
            "source_latest_date": result["source_latest_date"],
        },
    }
    if checkpoint is not None:
        checkpoint("research_snapshot.coverage.before_cache_write")
    set_json(_redis_key(), response, ttl_seconds=DATA_COVERAGE_REDIS_TTL_SECONDS)
    return response


def _redis_key() -> str:
    return cache_key("data_coverage_snapshot", DATA_COVERAGE_SNAPSHOT_SCOPE, DATA_COVERAGE_QUERY_VERSION)


def _load_snapshot() -> dict[str, Any] | None:
    if not _snapshot_table_exists():
        return None
    row = fetch_one(
        """
        SELECT source_latest_date, dataset_count, status_counts, action_counts,
               snapshot, generated_at
        FROM data_coverage_snapshots
        WHERE snapshot_scope = :scope
          AND query_version = :query_version
        """,
        {
            "scope": DATA_COVERAGE_SNAPSHOT_SCOPE,
            "query_version": DATA_COVERAGE_QUERY_VERSION,
        },
    )
    if not row or not isinstance(row.get("snapshot"), dict):
        return None
    snapshot = dict(row["snapshot"])
    generated_at = row.get("generated_at")
    source_latest = row.get("source_latest_date")
    snapshot.update(
        {
            "query_mode": "data_coverage_snapshot",
            "snapshot": {
                "snapshot_hit": True,
                "scope": DATA_COVERAGE_SNAPSHOT_SCOPE,
                "query_version": DATA_COVERAGE_QUERY_VERSION,
                "generated_at": generated_at.isoformat() if hasattr(generated_at, "isoformat") else str(generated_at) if generated_at else None,
                "source_latest_date": source_latest.isoformat() if isinstance(source_latest, date) else str(source_latest) if source_latest else None,
                "dataset_count": int(row.get("dataset_count") or 0),
            },
        }
    )
    return snapshot


def _save_snapshot(result: dict[str, Any], *, source_latest_date: date | None) -> None:
    if not _snapshot_table_exists():
        return
    execute(
        """
        INSERT INTO data_coverage_snapshots (
            snapshot_scope, query_version, source_latest_date, dataset_count,
            status_counts, action_counts, snapshot, generated_at
        )
        VALUES (
            :scope, :query_version, :source_latest_date, :dataset_count,
            CAST(:status_counts AS jsonb), CAST(:action_counts AS jsonb),
            CAST(:snapshot AS jsonb), now()
        )
        ON CONFLICT (snapshot_scope, query_version)
        DO UPDATE SET
            source_latest_date = EXCLUDED.source_latest_date,
            dataset_count = EXCLUDED.dataset_count,
            status_counts = EXCLUDED.status_counts,
            action_counts = EXCLUDED.action_counts,
            snapshot = EXCLUDED.snapshot,
            generated_at = now()
        """,
        {
            "scope": DATA_COVERAGE_SNAPSHOT_SCOPE,
            "query_version": DATA_COVERAGE_QUERY_VERSION,
            "source_latest_date": source_latest_date,
            "dataset_count": int(result.get("policy_count") or len(result.get("datasets") or [])),
            "status_counts": json.dumps(result.get("status_counts") or {}, ensure_ascii=False, default=str),
            "action_counts": json.dumps(result.get("action_counts") or {}, ensure_ascii=False, default=str),
            "snapshot": json.dumps(result, ensure_ascii=False, default=str),
        },
    )


def _data_coverage_quality_gate(*, as_of: date) -> dict[str, Any]:
    return assess_required_datasets(
        ["daily", "daily_basic", "adj_factors", "stock_fund_flow_daily", "factor_snapshots"],
        as_of=as_of,
    )


def _snapshot_table_exists() -> bool:
    try:
        return bool(fetch_val("SELECT to_regclass('public.data_coverage_snapshots')"))
    except Exception:
        return False


def _parse_date(value: Any) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _coverage_issue_summary(datasets: list[dict[str, Any]]) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    actionable: list[dict[str, Any]] = []
    known_limits: list[dict[str, Any]] = []
    for item in datasets:
        status = str(item.get("status") or "")
        interpretation = item.get("coverage_interpretation") or {}
        if status == "ready" and not item.get("warnings"):
            continue
        policy = item.get("policy") or {}
        issue = {
            "key": policy.get("key"),
            "label": policy.get("label"),
            "status": status,
            "recommended_action": item.get("recommended_action"),
            "category": interpretation.get("category"),
            "actionable_gap": bool(interpretation.get("actionable_gap")),
            "display_level": interpretation.get("display_level"),
            "explanation": interpretation.get("explanation"),
            "coverage": item.get("coverage") or {},
            "warnings": item.get("warnings") or [],
        }
        issues.append(issue)
        if issue["actionable_gap"]:
            actionable.append(issue)
        elif status != "ready":
            known_limits.append(issue)
    return {
        "issue_count": len(issues),
        "actionable_gap_count": len(actionable),
        "known_limit_count": len(known_limits),
        "actionable_gaps": actionable,
        "known_limits": known_limits,
        "items": issues,
    }
