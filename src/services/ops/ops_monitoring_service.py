from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Any

from src.config import data_quality_gate_config as dq_config
from src.config import llm_raw_capture_config as rawcap_cfg
from src.config.domain_env import env_int
from src.config.settings import settings
from src.infrastructure.cache import (
    cache_key,
    cache_runtime_status,
    get_json as cache_get_json,
    set_json as cache_set_json,
)
from src.infrastructure.llm_usage_meter import llm_usage_budget_summary_with_rawcap
from src.infrastructure.postgres import fetch_all
from src.infrastructure.sql_identifiers import require_column, require_table
from src.infrastructure.startup_observability import startup_runtime_status
from src.infrastructure.tushare_client import get_tushare_runtime_telemetry
from src.services.ops import config_service
from src.services.data_sync.data_freshness import (
    dataset_specs,
    expected_open_trade_dates,
    lag_status as _lag_status,
    latest_closed_trade_date as _latest_closed_trade_date,
    latest_ok_dataset_dates as _latest_ok_dataset_dates,
    latest_open_trade_date as _latest_open_trade_date,
)
from src.services.data_sync.data_quality_gate_service import (
    assess_data_quality_batch,
    tables_exist_batch,
)
from src.services.market.market_backfill_service import DATASET_LABEL, DATASET_TABLE
from src.services.data_sync.scheduler_service import list_jobs
from src.services.data_sync.worker_health_service import worker_heartbeat_snapshot
from src.services.data_sync.task_execution_policy import TASK_QUEUE_NAMES

logger = logging.getLogger(__name__)


DATA_QUALITY_GATE_DASHBOARD_DATASETS: tuple[tuple[str, str], ...] = (
    ("daily", "daily"),
    ("daily_basic", "daily_basic"),
    ("adj_factors", "adj_factors"),
    ("fund_flow", "stock_fund_flow_daily"),
    ("factor_snapshots", "factor_snapshots"),
)

# B-P0-4 ③:冷重算集合查询的有界并发——P2 连接预算紧(API+worker 峰值可达 60/max 100),
# 禁无界 gather;4 = 收益拐点(查询 ~15 条·串行尾延主导项是少数大聚合)。
_DASHBOARD_QUERY_CONCURRENCY = 4

_MARKET_CLOSE = dtime(15, 0)  # 与 data_freshness._MARKET_CLOSE 同值(对拍单测钉防漂移)

_MARKET_BOUNDARY_TABLES: tuple[tuple[str, str], ...] = (
    ("ts_daily_quotes", "trade_date"),
    ("ts_daily_basic", "trade_date"),
    ("ts_stock_fund_flows", "trade_date"),
    ("ts_event_returns", "event_time"),
)

_DATA_LAG_EXTRA_DATASETS = ("adj_factors", "stock_fund_flow_daily", "dragon_tiger_details", "factor_snapshots")

_COVERAGE_SUMMARY_LATEST_TABLES = frozenset({"ts_daily_quotes", "ts_daily_basic", "ts_adj_factors"})
_TOP1_LATEST_TABLES = frozenset({"ts_stock_fund_flows", "ts_factor_snapshots"})
_BOUNDED_LATEST_TABLES = frozenset({*_TOP1_LATEST_TABLES, "ts_dragon_tiger_details"})
_DASHBOARD_LATEST_LOOKBACK_DAYS = 365
_TIMESCALE_POLICY_LONG_TERM_NO_SUCCESS = timedelta(hours=24)

_FINANCIAL_LAG_TABLES: tuple[tuple[str, str, str], ...] = (
    ("financial_indicators", "财务指标", "financial_indicators"),
    ("income_statements", "利润表", "income_statements"),
    ("balance_sheets", "资产负债表", "balance_sheets"),
    ("cashflow_statements", "现金流量表", "cashflow_statements"),
)


def _rows(sql: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    return fetch_all(sql, params or {})


def _monitor_iso(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _timescale_policy_has_no_recent_success(
    last_successful_finish: Any,
    *,
    now: datetime,
) -> bool:
    """Whether a policy has gone more than 24 hours without a success."""
    if last_successful_finish is None:
        return True
    value = last_successful_finish
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return True
    if not isinstance(value, datetime):
        return True
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    else:
        value = value.astimezone(timezone.utc)
    current = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    current = current.astimezone(timezone.utc)
    return value < current - _TIMESCALE_POLICY_LONG_TERM_NO_SUCCESS


def timescale_policy_health() -> dict[str, Any]:
    """Observe compression/retention policy state without changing schedules."""
    try:
        rows = _rows(
            """
            SELECT
                jobs.job_id,
                jobs.proc_name,
                jobs.hypertable_schema,
                jobs.hypertable_name,
                jobs.schedule_interval,
                jobs.next_start,
                stats.last_run_status,
                stats.last_successful_finish,
                stats.total_runs,
                stats.total_successes,
                stats.total_failures,
                stats.job_status
            FROM timescaledb_information.jobs AS jobs
            LEFT JOIN timescaledb_information.job_stats AS stats
              ON stats.job_id = jobs.job_id
            WHERE jobs.proc_name IN ('policy_compression', 'policy_retention')
            ORDER BY
                jobs.hypertable_schema,
                jobs.hypertable_name,
                jobs.proc_name,
                jobs.job_id
            """
        )
    except Exception:  # noqa: BLE001 - optional Timescale catalog may be absent
        logger.warning("Timescale lifecycle policy observation unavailable", exc_info=True)
        return {
            "available": False,
            "degraded": True,
            "policies": [],
            "failed_count": 0,
            "long_term_failure_count": 0,
        }
    policies: list[dict[str, Any]] = []
    observed_now = datetime.now(timezone.utc)
    for row in rows:
        last_status = str(row.get("last_run_status") or "")
        total_failures = int(row.get("total_failures") or 0)
        failed = bool(last_status and last_status.lower() not in {"success", "succeeded"})
        long_term_failure = _timescale_policy_has_no_recent_success(
            row.get("last_successful_finish"),
            now=observed_now,
        )
        policies.append(
            {
                "job_id": int(row["job_id"]),
                "policy": row.get("proc_name"),
                "hypertable_schema": row.get("hypertable_schema"),
                "hypertable_name": row.get("hypertable_name"),
                "schedule_interval": (
                    str(row["schedule_interval"])
                    if row.get("schedule_interval") is not None
                    else None
                ),
                "next_start": _monitor_iso(row.get("next_start")),
                "last_run_status": row.get("last_run_status"),
                "last_successful_finish": _monitor_iso(
                    row.get("last_successful_finish")
                ),
                "job_status": row.get("job_status"),
                "total_runs": int(row.get("total_runs") or 0),
                "total_successes": int(row.get("total_successes") or 0),
                "total_failures": total_failures,
                "failed": failed,
                "long_term_failure": long_term_failure,
            }
        )
    return {
        "available": True,
        "degraded": False,
        "policies": policies,
        "failed_count": sum(1 for row in policies if row["failed"]),
        "long_term_failure_count": sum(
            1 for row in policies if row["long_term_failure"]
        ),
    }


def _section(fn, fallback: Any) -> Any:
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 - monitoring must degrade instead of failing the page
        # 回炉②(2026-07-16):段级降级必须可观测——真库门曾把 UNION 类型炸演成「空段」
        # (tasks.recent 20→0 读作无任务)。degraded=True 显式标坏段(错≠空);正常路径
        # 无此键=JSON 对拍零噪音。
        if isinstance(fallback, dict):
            return {**fallback, "degraded": True, "error": str(exc)[:300]}
        return fallback


def _project(row: dict[str, Any], keys: tuple[str, ...], rename: dict[str, str] | None = None) -> dict[str, Any]:
    """按旧 SELECT 列序投影打包行 → 原 shape(超集列裁掉·键序锁死)。"""
    src = rename or {}
    return {key: row.get(src.get(key, key)) for key in keys}


def _split_sections(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        out.setdefault(str(row.get("section")), []).append(row)
    for section_rows in out.values():
        section_rows.sort(key=lambda r: int(r.get("ord") or 0))
    return out


# ============================================================================
# B-P0-4(2026-07-16):冷重算 157 条 SQL 收敛 → 健康 ≤16 条；有界空臂 fallback ≤17 条
# 手法:同表多段 UNION ALL 打包(段内 ORDER/LIMIT 进子查询+ord 保序)/同表多状态计数
# FILTER 合并/派生聚合挪 Python(status_counts=Σ type_counts)/跨 section 共享不变量
# (exists 批·日历包·MAX 批·registry)。★等价红线:一律原生列类型(禁 jsonb 打包——
# date/numeric 提前转型会破缓存后 JSON 等价);聚合值列与明细值列分列(SUM 类型提升
# 不污染明细行);shape 由 _project 按旧列序恢复。
# ============================================================================

_TASK_ACTIVE_KEYS = (
    "id", "task_type", "queue_name", "status", "current_stage",
    "progress_current", "progress_total", "retry_count", "max_retries",
    "created_by_user_id", "account_id", "scheduled_at", "started_at",
    "last_heartbeat_at", "updated_at", "error_code", "error_summary",
)
_TASK_RECENT_ERROR_KEYS = ("id", "task_type", "status", "current_stage", "error_code", "error_summary", "updated_at", "finished_at")
_TASK_RECENT_KEYS = (
    "id", "task_type", "status", "current_stage", "progress_current", "progress_total",
    "retry_count", "max_retries", "created_by_user_id", "account_id",
    "scheduled_at", "started_at", "finished_at", "updated_at", "error_code", "error_summary",
)


def _fetch_task_runs_bundle(hours: int) -> dict[str, list[dict[str, Any]]]:
    """task_runs 单条打包:原 _task_summary 5 条 + worker task_queue 3 条 → 1 条 5 段。
    status_counts 由 type_counts 派生(Σ_type=同窗口同 status 总数);recent_by_type 由
    type_counts 重排序截断;stale_queued 并进 queue 段 FILTER(status='queued' 组内同谓词)。"""
    rows = _rows(
        """
        WITH active AS (
            SELECT id, task_type, queue_name, status, current_stage,
                   progress_current, progress_total, retry_count, max_retries,
                   created_by_user_id, account_id, scheduled_at, started_at,
                   last_heartbeat_at, finished_at, updated_at, error_code, error_summary,
                   row_number() OVER (ORDER BY priority DESC, scheduled_at NULLS FIRST, id ASC) AS ord
            FROM task_runs
            WHERE status IN ('queued', 'running')
            ORDER BY priority DESC, scheduled_at NULLS FIRST, id ASC
            LIMIT 30
        ), recent_errors AS (
            SELECT id, task_type, status, current_stage, error_code, error_summary, updated_at, finished_at,
                   row_number() OVER (ORDER BY updated_at DESC, id DESC) AS ord
            FROM task_runs
            WHERE status IN ('failed', 'cancelled')
              AND updated_at >= now() - (:hours * INTERVAL '1 hour')
            ORDER BY updated_at DESC, id DESC
            LIMIT 20
        ), recent AS (
            SELECT id, task_type, status, current_stage, progress_current, progress_total,
                   retry_count, max_retries, created_by_user_id, account_id,
                   scheduled_at, started_at, finished_at, updated_at, error_code, error_summary,
                   row_number() OVER (ORDER BY id DESC) AS ord
            FROM task_runs
            ORDER BY id DESC
            LIMIT 20
        ), type_counts AS (
            SELECT task_type, status, COUNT(*) AS cnt,
                   row_number() OVER (ORDER BY task_type, status) AS ord
            FROM task_runs
            WHERE created_at >= now() - (:hours * INTERVAL '1 hour')
            GROUP BY task_type, status
        ), queue_status AS (
            SELECT queue_name, status, COUNT(*) AS cnt,
                   MIN(scheduled_at) AS oldest_scheduled_at,
                   MAX(updated_at) AS latest_updated_at,
                   COUNT(*) FILTER (
                       WHERE error_code = 'STALE_QUEUED_REDISPATCH'
                          OR scheduled_at < now() - INTERVAL '5 minutes'
                   ) AS stale_cnt,
                   row_number() OVER (ORDER BY queue_name, status) AS ord
            FROM task_runs
            WHERE status IN ('queued', 'running')
            GROUP BY queue_name, status
        )
        SELECT 'active' AS section, ord, id, task_type, queue_name, status, current_stage,
               progress_current, progress_total, retry_count, max_retries,
               created_by_user_id, account_id, scheduled_at, started_at,
               last_heartbeat_at, finished_at, updated_at, error_code, error_summary,
               NULL::bigint AS cnt, NULL::timestamptz AS oldest_scheduled_at,
               NULL::timestamptz AS latest_updated_at, NULL::bigint AS stale_cnt
        FROM active
        UNION ALL
        SELECT 'recent_errors', ord, id, task_type, NULL::text, status, current_stage,
               NULL::integer, NULL::integer, NULL::integer, NULL::integer, NULL::bigint,
               NULL::bigint, NULL::timestamptz, NULL::timestamptz, NULL::timestamptz, finished_at,
               updated_at, error_code, error_summary,
               NULL::bigint, NULL::timestamptz, NULL::timestamptz, NULL::bigint
        FROM recent_errors
        UNION ALL
        SELECT 'recent', ord, id, task_type, NULL::text, status, current_stage,
               progress_current, progress_total, retry_count, max_retries,
               created_by_user_id, account_id, scheduled_at, started_at,
               NULL::timestamptz, finished_at, updated_at, error_code, error_summary,
               NULL::bigint, NULL::timestamptz, NULL::timestamptz, NULL::bigint
        FROM recent
        UNION ALL
        SELECT 'type_counts', ord, NULL::bigint, task_type, NULL::text, status, NULL::text,
               NULL::integer, NULL::integer, NULL::integer, NULL::integer, NULL::bigint,
               NULL::bigint, NULL::timestamptz, NULL::timestamptz, NULL::timestamptz,
               NULL::timestamptz, NULL::timestamptz, NULL::text, NULL::text,
               cnt, NULL::timestamptz, NULL::timestamptz, NULL::bigint
        FROM type_counts
        UNION ALL
        SELECT 'queue_status', ord, NULL::bigint, NULL::text, queue_name, status, NULL::text,
               NULL::integer, NULL::integer, NULL::integer, NULL::integer, NULL::bigint,
               NULL::bigint, NULL::timestamptz, NULL::timestamptz, NULL::timestamptz,
               NULL::timestamptz, NULL::timestamptz, NULL::text, NULL::text,
               cnt, oldest_scheduled_at, latest_updated_at, stale_cnt
        FROM queue_status
        ORDER BY section, ord
        """,
        {"hours": int(hours)},
    )
    return _split_sections([dict(r) for r in rows])


def _task_summary_from_bundle(bundle: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    type_rows = [
        {"task_type": row.get("task_type"), "status": row.get("status"), "count": row.get("cnt")}
        for row in bundle.get("type_counts", [])
    ]
    status_agg: dict[str, int] = {}
    for row in type_rows:
        key = str(row.get("status"))
        status_agg[key] = status_agg.get(key, 0) + int(row.get("count") or 0)
    return {
        "active": [_project(row, _TASK_ACTIVE_KEYS) for row in bundle.get("active", [])],
        "status_counts": [{"status": key, "count": status_agg[key]} for key in sorted(status_agg)],
        "type_counts": type_rows,
        "recent_errors": [_project(row, _TASK_RECENT_ERROR_KEYS) for row in bundle.get("recent_errors", [])],
        "recent": [_project(row, _TASK_RECENT_KEYS) for row in bundle.get("recent", [])],
    }


def _task_queue_from_bundle(bundle: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """原 worker_health_service.task_queue_depth_snapshot(3 条)→ 从 task 打包组装(0 条)。"""
    queue_rows = [
        _project(row, ("queue_name", "status", "count", "oldest_scheduled_at", "latest_updated_at"), rename={"count": "cnt"})
        for row in bundle.get("queue_status", [])
    ]
    type_rows = [
        {"task_type": row.get("task_type"), "status": row.get("status"), "count": row.get("cnt")}
        for row in bundle.get("type_counts", [])
    ]
    recent_by_type = sorted(
        type_rows,
        key=lambda row: (-int(row.get("count") or 0), str(row.get("task_type") or ""), str(row.get("status") or "")),
    )[:30]
    totals = {"queued": 0, "running": 0}
    by_queue = {
        queue_name: {"queued": 0, "running": 0, "stale_queued": 0}
        for queue_name in TASK_QUEUE_NAMES
    }
    stale_total = 0
    for row in bundle.get("queue_status", []):
        status = str(row.get("status") or "")
        queue_name = str(row.get("queue_name") or "default")
        queue_counts = by_queue.setdefault(queue_name, {"queued": 0, "running": 0, "stale_queued": 0})
        if status in totals:
            count = int(row.get("cnt") or 0)
            totals[status] += count
            queue_counts[status] += count
        if status == "queued":
            stale_count = int(row.get("stale_cnt") or 0)
            stale_total += stale_count
            queue_counts["stale_queued"] += stale_count
    return {
        "queue_status": queue_rows,
        "by_queue": by_queue,
        "recent_by_type": recent_by_type,
        "queued_total": totals["queued"],
        "running_total": totals["running"],
        "stale_queued_total": stale_total,
    }


_SYNC_JOB_KEYS = (
    "id", "job_type", "datasets", "start_date", "end_date", "status",
    "total_days", "done_days", "fail_days", "total_rows",
    "started_at", "finished_at", "error_message",
)
_SYNC_PROGRESS_KEYS = ("dataset", "trade_date", "status", "rows_synced", "error_message", "updated_at")


def _fetch_sync_jobs_bundle() -> dict[str, list[dict[str, Any]]]:
    rows = _rows(
        """
        WITH active AS (
            SELECT id, job_type, datasets, start_date, end_date, status,
                   total_days, done_days, fail_days, total_rows,
                   started_at, finished_at, error_message,
                   row_number() OVER (ORDER BY id DESC) AS ord
            FROM sync_jobs
            WHERE status = 'RUNNING'
            ORDER BY id DESC
            LIMIT 10
        ), recent AS (
            SELECT id, job_type, datasets, start_date, end_date, status,
                   total_days, done_days, fail_days, total_rows,
                   started_at, finished_at, error_message,
                   row_number() OVER (ORDER BY id DESC) AS ord
            FROM sync_jobs
            ORDER BY id DESC
            LIMIT 20
        )
        SELECT 'active' AS section, * FROM active
        UNION ALL
        SELECT 'recent', * FROM recent
        ORDER BY section, ord
        """
    )
    return _split_sections([dict(r) for r in rows])


def _fetch_sync_progress_bundle(hours: int) -> dict[str, list[dict[str, Any]]]:
    rows = _rows(
        """
        WITH counts AS (
            SELECT dataset, status, COUNT(*) AS cnt, COALESCE(SUM(rows_synced), 0) AS sum_rows,
                   row_number() OVER (ORDER BY dataset, status) AS ord
            FROM data_sync_progress
            WHERE updated_at >= now() - (:hours * INTERVAL '1 hour')
            GROUP BY dataset, status
        ), errors AS (
            SELECT dataset, trade_date, status, rows_synced, error_message, updated_at,
                   row_number() OVER (ORDER BY updated_at DESC) AS ord
            FROM data_sync_progress
            WHERE status = 'FAIL'
            ORDER BY updated_at DESC
            LIMIT 20
        ), recent AS (
            SELECT dataset, trade_date, status, rows_synced, error_message, updated_at,
                   row_number() OVER (ORDER BY updated_at DESC) AS ord
            FROM data_sync_progress
            ORDER BY updated_at DESC
            LIMIT 30
        )
        SELECT 'counts' AS section, ord, dataset, status, cnt, sum_rows,
               NULL::date AS trade_date, NULL::integer AS rows_synced,
               NULL::text AS error_message, NULL::timestamptz AS updated_at
        FROM counts
        UNION ALL
        SELECT 'errors', ord, dataset, status, NULL::bigint, NULL::bigint,
               trade_date, rows_synced, error_message, updated_at
        FROM errors
        UNION ALL
        SELECT 'recent', ord, dataset, status, NULL::bigint, NULL::bigint,
               trade_date, rows_synced, error_message, updated_at
        FROM recent
        ORDER BY section, ord
        """,
        {"hours": int(hours)},
    )
    return _split_sections([dict(r) for r in rows])


def _sync_summary_from_bundles(jobs: dict[str, list[dict[str, Any]]], progress: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    return {
        "active_jobs": [_project(row, _SYNC_JOB_KEYS) for row in jobs.get("active", [])],
        "recent_jobs": [_project(row, _SYNC_JOB_KEYS) for row in jobs.get("recent", [])],
        "progress_counts": [
            {"dataset": row.get("dataset"), "status": row.get("status"), "count": row.get("cnt"), "rows_synced": row.get("sum_rows")}
            for row in progress.get("counts", [])
        ],
        "recent_progress_errors": [_project(row, _SYNC_PROGRESS_KEYS) for row in progress.get("errors", [])],
        "recent_progress": [_project(row, _SYNC_PROGRESS_KEYS) for row in progress.get("recent", [])],
    }


_UNIT_ERROR_KEYS = (
    "id", "task_run_id", "group_key", "dataset", "provider", "entity_type", "entity_id",
    "window_start", "window_end", "status", "attempt_count", "max_attempts",
    "error_code", "error_summary", "updated_at",
)
_UNIT_RECENT_KEYS = (
    "id", "task_run_id", "group_key", "dataset", "provider", "entity_type", "entity_id",
    "window_start", "window_end", "status", "attempt_count", "max_attempts",
    "rows_fetched", "rows_written", "updated_at",
)


def _fetch_sync_units_bundle(hours: int) -> dict[str, list[dict[str, Any]]]:
    rows = _rows(
        """
        WITH status_counts AS (
            SELECT status, COUNT(*) AS cnt, row_number() OVER (ORDER BY status) AS ord
            FROM data_sync_units
            WHERE updated_at >= now() - (:hours * INTERVAL '1 hour')
            GROUP BY status
        ), group_counts AS (
            SELECT group_key, dataset, provider, status, COUNT(*) AS cnt,
                   row_number() OVER (ORDER BY MAX(updated_at) DESC) AS ord
            FROM data_sync_units
            WHERE updated_at >= now() - (:hours * INTERVAL '1 hour')
            GROUP BY group_key, dataset, provider, status
            ORDER BY MAX(updated_at) DESC
            LIMIT 80
        ), recent_errors AS (
            SELECT id, task_run_id, group_key, dataset, provider, entity_type, entity_id,
                   window_start, window_end, status, attempt_count, max_attempts,
                   error_code, error_summary, updated_at,
                   row_number() OVER (ORDER BY updated_at DESC, id DESC) AS ord
            FROM data_sync_units
            WHERE status = 'FAILED'
            ORDER BY updated_at DESC, id DESC
            LIMIT 30
        ), recent AS (
            SELECT id, task_run_id, group_key, dataset, provider, entity_type, entity_id,
                   window_start, window_end, status, attempt_count, max_attempts,
                   rows_fetched, rows_written, updated_at,
                   row_number() OVER (ORDER BY updated_at DESC, id DESC) AS ord
            FROM data_sync_units
            ORDER BY updated_at DESC, id DESC
            LIMIT 30
        )
        SELECT 'status_counts' AS section, ord, NULL::bigint AS id, NULL::bigint AS task_run_id,
               NULL::text AS group_key,
               NULL::text AS dataset, NULL::text AS provider, NULL::text AS entity_type,
               NULL::text AS entity_id,
               NULL::date AS window_start, NULL::date AS window_end, status,
               NULL::integer AS attempt_count,
               NULL::integer AS max_attempts, NULL::text AS error_code, NULL::text AS error_summary,
               NULL::integer AS rows_fetched, NULL::integer AS rows_written,
               NULL::timestamptz AS updated_at, cnt
        FROM status_counts
        UNION ALL
        SELECT 'group_counts', ord, NULL::bigint, NULL::bigint, group_key, dataset, provider,
               NULL::text, NULL::text,
               NULL::date, NULL::date, status, NULL::integer, NULL::integer, NULL::text,
               NULL::text, NULL::integer, NULL::integer, NULL::timestamptz, cnt
        FROM group_counts
        UNION ALL
        SELECT 'recent_errors', ord, id, task_run_id, group_key, dataset, provider, entity_type, entity_id,
               window_start, window_end, status, attempt_count, max_attempts,
               error_code, error_summary, NULL::integer, NULL::integer, updated_at, NULL::bigint
        FROM recent_errors
        UNION ALL
        SELECT 'recent', ord, id, task_run_id, group_key, dataset, provider, entity_type, entity_id,
               window_start, window_end, status, attempt_count, max_attempts,
               NULL::text, NULL::text, rows_fetched, rows_written, updated_at, NULL::bigint
        FROM recent
        ORDER BY section, ord
        """,
        {"hours": int(hours)},
    )
    return _split_sections([dict(r) for r in rows])


def _sync_units_summary_from_bundle(bundle: dict[str, list[dict[str, Any]]] | None) -> dict[str, Any]:
    if bundle is None:
        return {"status_counts": [], "group_counts": [], "recent_errors": [], "recent": [], "note": "data_sync_units table missing"}
    return {
        "status_counts": [
            {"status": row.get("status"), "count": row.get("cnt")} for row in bundle.get("status_counts", [])
        ],
        "group_counts": [
            {"group_key": row.get("group_key"), "dataset": row.get("dataset"), "provider": row.get("provider"), "status": row.get("status"), "count": row.get("cnt")}
            for row in bundle.get("group_counts", [])
        ],
        "recent_errors": [_project(row, _UNIT_ERROR_KEYS) for row in bundle.get("recent_errors", [])],
        "recent": [_project(row, _UNIT_RECENT_KEYS) for row in bundle.get("recent", [])],
    }


_MARKET_TABLE_DATASET = {
    "ts_daily_quotes": "daily",
    "ts_daily_basic": "daily_basic",
    "ts_stock_fund_flows": "stock_fund_flow_daily",
}
_MARKET_SUMMARY_BOUND_TABLES = ("ts_daily_quotes", "ts_daily_basic")


def _fetch_market_bundle(existing: set[str], registry_latest: dict[str, date | None] | None = None) -> dict[str, Any]:
    """Fetch progress, market bounds, and row estimates in one primary query.

    Quotes/basic bounds use the READY coverage summary as an all-or-none group.
    An incomplete group gets one physical bounds-only fallback. A primary-query
    failure retries one complete bundle against the monthly summary, then falls
    back to one complete physical bundle if monthly is unavailable or incomplete.
    Fund-flow registry and event timestamp semantics remain on their existing
    physical arms.
    """
    registry = registry_latest or {}
    table_names = [table for table, _ in _MARKET_BOUNDARY_TABLES if table in existing]
    requested_summary_tables = [
        table for table in _MARKET_SUMMARY_BOUND_TABLES if table in existing
    ]
    physical_segments: dict[str, str] = {}
    physical_params: dict[str, tuple[str, date]] = {}
    for idx, (table_name, date_col) in enumerate(_MARKET_BOUNDARY_TABLES):
        if table_name not in existing:
            continue
        if date_col == "event_time":
            physical_segments[table_name] = (
                f"SELECT '{table_name}' AS table_name, NULL::date AS earliest_d, NULL::date AS latest_d,"
                f" (SELECT {date_col} FROM {table_name} ORDER BY {date_col} ASC LIMIT 1) AS earliest_ts,"
                f" (SELECT {date_col} FROM {table_name} ORDER BY {date_col} DESC LIMIT 1) AS latest_ts"
            )
            continue
        registry_hit = None
        if table_name not in _MARKET_SUMMARY_BOUND_TABLES:
            registry_hit = registry.get(_MARKET_TABLE_DATASET.get(table_name, ""))
        if isinstance(registry_hit, date):
            param_name = f"mkt_latest_{idx}"
            latest_expr = f"CAST(:{param_name} AS date)"
            physical_params[table_name] = (param_name, registry_hit)
        else:
            latest_expr = f"(SELECT {date_col} FROM {table_name} ORDER BY {date_col} DESC LIMIT 1)"
        physical_segments[table_name] = (
            f"SELECT '{table_name}' AS table_name,"
            f" (SELECT {date_col} FROM {table_name} ORDER BY {date_col} ASC LIMIT 1) AS earliest_d,"
            f" {latest_expr} AS latest_d,"
            f" NULL::timestamptz AS earliest_ts, NULL::timestamptz AS latest_ts"
        )

    def _bounds_sql(names: list[str]) -> str:
        segments = [physical_segments[table] for table in names]
        return " UNION ALL ".join(segments) if segments else (
            "SELECT NULL::text AS table_name, NULL::date AS earliest_d, NULL::date AS latest_d,"
            " NULL::timestamptz AS earliest_ts, NULL::timestamptz AS latest_ts WHERE FALSE"
        )

    def _params_for(names: list[str]) -> dict[str, date]:
        return {
            param_name: value
            for table in names
            if table in physical_params
            for param_name, value in (physical_params[table],)
        }

    def _bundle_sql(bounds_sql: str, *, summary_ctes: str = "") -> str:
        return f"""
        WITH {summary_ctes}datasets AS (
            SELECT dataset, MIN(trade_date) AS earliest, MAX(trade_date) AS latest, COUNT(*) AS progress_rows,
                   row_number() OVER (ORDER BY dataset) AS ord
            FROM data_sync_progress
            GROUP BY dataset
        ), bounds AS (
            {bounds_sql}
        ), est AS (
            SELECT t.tbl AS table_name, COALESCE(NULLIF(agg.rows_est, 0), pc.rows_est, 0) AS rows_est
            FROM unnest(CAST(:tables AS text[])) AS t(tbl)
            LEFT JOIN (
                SELECT ch.hypertable_name, SUM(GREATEST(c.reltuples, 0))::bigint AS rows_est
                FROM timescaledb_information.chunks ch
                JOIN pg_class c ON c.relname = ch.chunk_name
                JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = ch.chunk_schema
                WHERE ch.hypertable_schema = 'public'
                  AND ch.hypertable_name = ANY(CAST(:tables AS text[]))
                GROUP BY ch.hypertable_name
            ) agg ON agg.hypertable_name = t.tbl
            LEFT JOIN LATERAL (
                SELECT GREATEST(pg.reltuples, 0)::bigint AS rows_est
                FROM pg_class pg
                WHERE pg.oid = to_regclass('public.' || t.tbl)
            ) pc ON TRUE
        )
        SELECT 'datasets' AS section, ord, dataset, earliest, latest, progress_rows,
               NULL::text AS table_name, NULL::date AS earliest_d, NULL::date AS latest_d,
               NULL::timestamptz AS earliest_ts, NULL::timestamptz AS latest_ts,
               NULL::bigint AS rows_est
        FROM datasets
        UNION ALL
        SELECT 'bounds', NULL::bigint, NULL::text, NULL::date, NULL::date, NULL::bigint,
               table_name, earliest_d, latest_d, earliest_ts, latest_ts, NULL::bigint
        FROM bounds
        UNION ALL
        SELECT 'estimate', NULL::bigint, NULL::text, NULL::date, NULL::date, NULL::bigint,
               table_name, NULL::date, NULL::date, NULL::timestamptz, NULL::timestamptz, rows_est
        FROM est
        ORDER BY section, ord
        """

    if not requested_summary_tables:
        rows = _rows(
            _bundle_sql(_bounds_sql(table_names)),
            {**_params_for(table_names), "tables": table_names},
        )
        return _split_sections([dict(row) for row in rows])

    summary_ctes = """
        requested_bounds(table_name, ord) AS (
            SELECT requested.table_name, requested.ordinality::bigint
            FROM unnest(CAST(:summary_tables AS text[])) WITH ORDINALITY
                 AS requested(table_name, ordinality)
        ), ready_summary AS (
            SELECT requested.table_name, requested.ord,
                   MIN(summary.earliest) AS earliest_d,
                   MAX(summary.latest) AS latest_d,
                   COUNT(summary.table_name) AS summary_rows,
                   BOOL_AND(summary.earliest IS NOT NULL AND summary.latest IS NOT NULL) AS summary_valid
            FROM requested_bounds requested
            JOIN data_coverage_summary_state state
              ON state.table_name = requested.table_name
             AND state.status = 'READY'
            LEFT JOIN data_coverage_summary summary
              ON summary.table_name = requested.table_name
            GROUP BY requested.table_name, requested.ord
        ), summary_gate AS (
            SELECT (SELECT COUNT(*) FROM ready_summary) =
                   (SELECT COUNT(*) FROM requested_bounds)
               AND NOT EXISTS (
                   SELECT 1 FROM ready_summary
                   WHERE summary_rows = 0 OR NOT summary_valid
                      OR earliest_d IS NULL OR latest_d IS NULL
               ) AS all_ready
        ),
        """
    summary_bounds = """
        SELECT summary.table_name, summary.earliest_d, summary.latest_d,
               NULL::timestamptz AS earliest_ts, NULL::timestamptz AS latest_ts
        FROM ready_summary summary
        CROSS JOIN summary_gate gate
        WHERE gate.all_ready
    """
    physical_main_tables = [
        table for table in table_names if table not in requested_summary_tables
    ]
    main_bounds_segments = [summary_bounds]
    main_bounds_segments.extend(physical_segments[table] for table in physical_main_tables)
    main_sql = _bundle_sql(" UNION ALL ".join(main_bounds_segments), summary_ctes=summary_ctes)
    main_params: dict[str, Any] = {
        **_params_for(physical_main_tables),
        "summary_tables": requested_summary_tables,
        "tables": table_names,
    }
    try:
        rows = _rows(main_sql, main_params)
    except Exception:  # noqa: BLE001 - summary dependency must not erase any market section
        logger.warning("dashboard market final summary bounds failed; trying monthly summary", exc_info=True)
        monthly_summary_ctes = """
        requested_bounds(table_name, ord) AS (
            SELECT requested.table_name, requested.ordinality::bigint
            FROM unnest(CAST(:summary_tables AS text[])) WITH ORDINALITY
                 AS requested(table_name, ordinality)
        ), ready_summary AS (
            SELECT requested.table_name, requested.ord,
                   MIN(summary.earliest) AS earliest_d,
                   MAX(summary.latest) AS latest_d,
                   COUNT(summary.table_name) AS summary_rows,
                   BOOL_AND(summary.earliest IS NOT NULL AND summary.latest IS NOT NULL) AS summary_valid
            FROM requested_bounds requested
            JOIN data_coverage_summary_state state
              ON state.table_name = requested.table_name
             AND state.status = 'READY'
            LEFT JOIN data_coverage_monthly_summary summary
              ON summary.table_name = requested.table_name
            GROUP BY requested.table_name, requested.ord
        ), summary_gate AS (
            SELECT (SELECT COUNT(*) FROM ready_summary) =
                   (SELECT COUNT(*) FROM requested_bounds)
               AND NOT EXISTS (
                   SELECT 1 FROM ready_summary
                   WHERE summary_rows = 0 OR NOT summary_valid
                      OR earliest_d IS NULL OR latest_d IS NULL
               ) AS all_ready
        ),
        """
        monthly_sql = _bundle_sql(
            " UNION ALL ".join(main_bounds_segments),
            summary_ctes=monthly_summary_ctes,
        )
        try:
            monthly_rows = _rows(monthly_sql, main_params)
        except Exception:  # noqa: BLE001 - physical truth is the final correctness fallback
            logger.warning(
                "dashboard market monthly summary bounds failed; using complete physical bundle",
                exc_info=True,
            )
        else:
            monthly_bundle = _split_sections([dict(row) for row in monthly_rows])
            valid_monthly_tables = {
                str(row.get("table_name"))
                for row in monthly_bundle.get("bounds", [])
                if row.get("table_name") in requested_summary_tables
                and isinstance(row.get("earliest_d"), date)
                and isinstance(row.get("latest_d"), date)
            }
            if valid_monthly_tables == set(requested_summary_tables):
                return monthly_bundle
            logger.warning(
                "dashboard market monthly summary bounds incomplete; using complete physical bundle"
            )
        rows = _rows(
            _bundle_sql(_bounds_sql(table_names)),
            {**_params_for(table_names), "tables": table_names},
        )
        return _split_sections([dict(row) for row in rows])

    bundle = _split_sections([dict(row) for row in rows])
    valid_summary_tables = {
        str(row.get("table_name"))
        for row in bundle.get("bounds", [])
        if row.get("table_name") in requested_summary_tables
        and isinstance(row.get("earliest_d"), date)
        and isinstance(row.get("latest_d"), date)
    }
    if valid_summary_tables != set(requested_summary_tables):
        fallback_rows = _rows(
            _bounds_sql(requested_summary_tables),
            _params_for(requested_summary_tables),
        )
        bounds_by_table = {
            str(row.get("table_name")): dict(row)
            for row in bundle.get("bounds", [])
            if row.get("table_name") not in requested_summary_tables
        }
        bounds_by_table.update({str(row.get("table_name")): dict(row) for row in fallback_rows})
        bundle["bounds"] = [
            bounds_by_table[table]
            for table in table_names
            if table in bounds_by_table
        ]
    return bundle


def _market_boundary_from_bundle(bundle: dict[str, list[dict[str, Any]]], existing: set[str]) -> dict[str, Any]:
    bounds_by_table = {str(row.get("table_name")): row for row in bundle.get("bounds", [])}
    est_by_table = {str(row.get("table_name")): row for row in bundle.get("estimate", [])}
    table_counts = []
    for table_name, date_col in _MARKET_BOUNDARY_TABLES:
        if table_name not in existing:
            # 旧 fast_table_summary 缺表形:exists=False → earliest/latest None·row_count 0
            table_counts.append({"table_name": table_name, "earliest": None, "latest": None, "rows": 0, "row_count_estimated": True})
            continue
        bound = bounds_by_table.get(table_name) or {}
        if date_col == "event_time":
            earliest, latest = bound.get("earliest_ts"), bound.get("latest_ts")
        else:
            earliest, latest = bound.get("earliest_d"), bound.get("latest_d")
        estimated = int((est_by_table.get(table_name) or {}).get("rows_est") or 0)
        has_rows = latest is not None  # 维度列 NOT NULL:有行 ⟺ 边界有值(旧 LIMIT 1 探针同判)
        row_count = estimated if estimated > 0 or not has_rows else 1
        table_counts.append(
            {
                "table_name": table_name,
                "earliest": earliest,
                "latest": latest,
                "rows": row_count,
                "row_count_estimated": True,
            }
        )
    datasets = [
        {"dataset": row.get("dataset"), "earliest": row.get("earliest"), "latest": row.get("latest"), "progress_rows": row.get("progress_rows")}
        for row in bundle.get("datasets", [])
    ]
    quote = table_counts[0]
    return {
        "quote_min": quote.get("earliest"),
        "quote_max": quote.get("latest"),
        "datasets": datasets,
        "table_counts": table_counts,
    }


def _fetch_calendar_bundle(now: datetime, window_days: int) -> dict[str, Any]:
    """trade_calendar 一条打包:today_open/prev_open + 两候选 expected 数组——供
    data_lag target(=today_open)、gate trade target(closed=15:00 规则二选一)与
    coverage expected 共用(原逐数据集重复日历查询 ~24 条)。
    等价:cal_date<=today 的开市日集合 ≡ cal_date<=today_open 的开市日集合
    ((today_open, today] 无开市日)→ expected 按 closed 归属选用即旧 end=closed 语义。"""
    row_list = _rows(
        """
        SELECT
            (SELECT MAX(cal_date) FROM trade_calendar
              WHERE cal_date <= :today AND COALESCE(is_open, 0) = 1) AS today_open,
            (SELECT MAX(cal_date) FROM trade_calendar
              WHERE cal_date <= :yesterday AND COALESCE(is_open, 0) = 1) AS prev_open,
            (SELECT array_agg(cal_date ORDER BY cal_date) FROM (
                SELECT cal_date FROM trade_calendar
                WHERE cal_date <= :today AND COALESCE(is_open, 0) = 1
                ORDER BY cal_date DESC LIMIT :window) t) AS expected_today,
            (SELECT array_agg(cal_date ORDER BY cal_date) FROM (
                SELECT cal_date FROM trade_calendar
                WHERE cal_date <= :yesterday AND COALESCE(is_open, 0) = 1
                ORDER BY cal_date DESC LIMIT :window) t2) AS expected_prev
        """,
        {"today": now.date(), "yesterday": now.date() - timedelta(days=1), "window": int(window_days)},
    )
    return dict(row_list[0]) if row_list else {}


def _closed_trade_date_from_calendar(cal: dict[str, Any], now: datetime) -> date | None:
    """data_freshness.latest_closed_trade_date 的日历包复刻(对拍单测钉防漂移):
    当日开市且 ≥15:00 → 当日;否则严格早于当日的最近开市日。"""
    today_open = cal.get("today_open")
    if isinstance(today_open, date) and today_open == now.date() and now.time() >= _MARKET_CLOSE:
        return today_open
    prev = cal.get("prev_open")
    return prev if isinstance(prev, date) else None


def _data_lag_summary_assemble(
    *,
    target: date | None,
    registry_latest: dict[str, date | None],
    reuse: dict[str, date | None],
    max_map: dict[str, date | None],
    existing: set[str],
) -> dict[str, Any]:
    """原 _data_lag_summary 的纯组装版(0 条查询):取值优先级 market 复用 > registry >
    MAX 批(旧逐表 MAX 扫改批·registry 缺该数据集=None 不当完整语义不变)。"""
    rows: list[dict[str, Any]] = []

    def add_trade_dataset(
        *,
        dataset: str,
        label: str,
        table_name: str,
        date_col: str = "trade_date",
        warn_after_days: int = dq_config.DATA_QUALITY_TRADE_WARN_TOLERANCE,
        next_action: str,
    ) -> None:
        if table_name in reuse:
            latest = reuse[table_name]
            exists = True  # market section 已统计到该表(缺表时 latest=None 仍诚实)
        elif registry_latest.get(dataset) is not None:
            latest = registry_latest[dataset]
            exists = True  # registry 有 OK 同步记录=表在(免大表 MAX)
        else:
            exists = table_name in existing
            latest = max_map.get(table_name) if exists else None
        status, severity, lag_days = _lag_status(latest=latest, target=target, warn_after_days=warn_after_days)
        rows.append(
            {
                "dataset": dataset,
                "label": label,
                "table": table_name,
                "date_col": date_col,
                "exists": exists,
                "latest": latest.isoformat() if latest else None,
                "target": target.isoformat() if target else None,
                "lag_days": lag_days,
                "status": status if exists else "table_missing",
                "severity": severity if exists else "fail",
                "next_action": next_action if status != "current" or not exists else "none",
            }
        )

    for dataset, table in DATASET_TABLE.items():
        add_trade_dataset(
            dataset=dataset,
            label=DATASET_LABEL.get(dataset, dataset),
            table_name=table,
            next_action="market.incremental_sync",
        )
    add_trade_dataset(dataset="adj_factors", label="复权因子", table_name="ts_adj_factors", next_action="market.adj_factor_backfill")
    add_trade_dataset(dataset="stock_fund_flow_daily", label="日级资金流", table_name="ts_stock_fund_flows", next_action="market.signal_backfill")
    add_trade_dataset(dataset="dragon_tiger_details", label="龙虎榜明细", table_name="ts_dragon_tiger_details", next_action="market.signal_backfill")
    add_trade_dataset(dataset="factor_snapshots", label="因子快照", table_name="ts_factor_snapshots", date_col="factor_date", next_action="factor.history_backfill")

    freshness_target = date.today() - timedelta(days=dq_config.DATA_QUALITY_FINANCIAL_FRESHNESS_WINDOW_DAYS)
    for dataset, label, table in _FINANCIAL_LAG_TABLES:
        exists = table in existing
        latest = max_map.get(table) if exists else None
        status, severity, lag_days = _lag_status(
            latest=latest,
            target=freshness_target,
            warn_after_days=dq_config.DATA_QUALITY_FINANCIAL_WARN_TOLERANCE,
        )
        rows.append(
            {
                "dataset": dataset,
                "label": label,
                "table": table,
                "date_col": "end_date",
                "exists": exists,
                "latest": latest.isoformat() if latest else None,
                "target": freshness_target.isoformat(),
                "lag_days": lag_days,
                "status": status if exists else "table_missing",
                "severity": severity if exists else "fail",
                "next_action": "fundamental.incremental_sync" if status != "current" or not exists else "none",
            }
        )

    return {
        "target_trade_date": target.isoformat() if target else None,
        "freshness_target_end_date": freshness_target.isoformat(),
        "rows": rows,
        "stale_count": sum(1 for row in rows if row.get("severity") in {"warn", "fail"}),
        "fail_count": sum(1 for row in rows if row.get("severity") == "fail"),
    }


def _data_quality_gate_summary_from_batch(verdicts: list[dict[str, Any]]) -> dict[str, Any]:
    rows = [{"key": key, **verdict} for (key, _), verdict in zip(DATA_QUALITY_GATE_DASHBOARD_DATASETS, verdicts)]
    stale_count = sum(1 for row in rows if row.get("status") == "stale")
    missing_count = sum(1 for row in rows if row.get("status") == "missing")
    # anomaly_count 是 flag-only rollup,**不参与 status**(status 只反映 freshness/coverage = 既有 grade 口径不变)。
    anomaly_count = sum(int((row.get("anomaly") or {}).get("count") or 0) for row in rows)
    status = "missing" if missing_count else ("stale" if stale_count else "fresh")
    return {
        "status": status,
        "rows": rows,
        "stale_count": stale_count,
        "missing_count": missing_count,
        "anomaly_count": anomaly_count,
    }


def _fetch_events_bundle() -> dict[str, list[dict[str, Any]]]:
    rows = _rows(
        """
        WITH status_counts AS (
            SELECT COALESCE(market_validation->>'status', 'empty') AS status, COUNT(*) AS cnt,
                   row_number() OVER (ORDER BY COALESCE(market_validation->>'status', 'empty')) AS ord
            FROM event_stock_impacts
            GROUP BY 1
        ), by_event_date AS (
            SELECT DATE(e.event_time) AS event_date,
                   COALESCE(i.market_validation->>'status', 'empty') AS status,
                   COUNT(*) AS cnt,
                   row_number() OVER (
                       ORDER BY DATE(e.event_time) DESC, COALESCE(i.market_validation->>'status', 'empty')
                   ) AS ord
            FROM event_stock_impacts i
            JOIN event_records e ON e.event_id = i.event_id
            WHERE e.event_time >= now() - INTERVAL '14 days'
            GROUP BY 1, 2
            ORDER BY event_date DESC, status
            LIMIT 80
        ), returns_by_horizon AS (
            SELECT horizon_days,
                   COUNT(*) AS cnt,
                   COUNT(return_pct) AS with_return,
                   ROUND(AVG(return_pct)::numeric, 6) AS avg_return_pct,
                   row_number() OVER (ORDER BY horizon_days) AS ord
            FROM ts_event_returns
            GROUP BY horizon_days
        )
        SELECT 'status_counts' AS section, ord, status, NULL::date AS event_date,
               NULL::integer AS horizon_days,
               cnt, NULL::bigint AS with_return, NULL::numeric AS avg_return_pct
        FROM status_counts
        UNION ALL
        SELECT 'by_event_date', ord, status, event_date, NULL::integer, cnt, NULL::bigint, NULL::numeric
        FROM by_event_date
        UNION ALL
        SELECT 'returns_by_horizon', ord, NULL::text, NULL::date, horizon_days, cnt, with_return, avg_return_pct
        FROM returns_by_horizon
        ORDER BY section, ord
        """
    )
    return _split_sections([dict(r) for r in rows])


def _event_validation_summary_from_bundle(bundle: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    return {
        "status_counts": [
            {"status": row.get("status"), "count": row.get("cnt")} for row in bundle.get("status_counts", [])
        ],
        "by_event_date": [
            {"event_date": row.get("event_date"), "status": row.get("status"), "count": row.get("cnt")}
            for row in bundle.get("by_event_date", [])
        ],
        "returns_by_horizon": [
            {"horizon_days": row.get("horizon_days"), "count": row.get("cnt"), "with_return": row.get("with_return"), "avg_return_pct": row.get("avg_return_pct")}
            for row in bundle.get("returns_by_horizon", [])
        ],
    }


_SCHED_RUN_KEYS = ("id", "job_name", "triggered_by", "status", "started_at", "finished_at", "latency_ms", "attempt_count", "error_message")
_SCHED_ERROR_KEYS = ("id", "job_name", "triggered_by", "status", "started_at", "finished_at", "error_message")
_SCHED_LATEST_KEYS = ("job_name", "status", "started_at", "finished_at", "latency_ms", "result_payload", "error_message")


def _fetch_job_runs_bundle(hours: int) -> dict[str, list[dict[str, Any]]]:
    rows = _rows(
        """
        WITH recent_runs AS (
            SELECT id, job_name, triggered_by, status, started_at, finished_at,
                   latency_ms, attempt_count, error_message,
                   row_number() OVER (ORDER BY id DESC) AS ord
            FROM job_runs
            ORDER BY id DESC
            LIMIT 20
        ), status_counts AS (
            SELECT status, COUNT(*) AS cnt, row_number() OVER (ORDER BY status) AS ord
            FROM job_runs
            WHERE started_at >= now() - (:hours * INTERVAL '1 hour')
            GROUP BY status
        ), recent_errors AS (
            SELECT id, job_name, triggered_by, status, started_at, finished_at, error_message,
                   row_number() OVER (ORDER BY id DESC) AS ord
            FROM job_runs
            WHERE status <> 'OK'
            ORDER BY id DESC
            LIMIT 20
        ), latest_by_job AS (
            SELECT DISTINCT ON (job_name)
                   job_name, status, started_at, finished_at, latency_ms,
                   result_payload, error_message,
                   0 AS ord
            FROM job_runs
            ORDER BY job_name, id DESC
        )
        SELECT 'recent_runs' AS section, ord, id, job_name, triggered_by, status, started_at,
               finished_at, latency_ms, attempt_count, error_message,
               NULL::jsonb AS result_payload, NULL::bigint AS cnt
        FROM recent_runs
        UNION ALL
        SELECT 'status_counts', ord, NULL::bigint, NULL::text, NULL::text, status,
               NULL::timestamptz, NULL::timestamptz, NULL::integer, NULL::integer,
               NULL::text, NULL::jsonb, cnt
        FROM status_counts
        UNION ALL
        SELECT 'recent_errors', ord, id, job_name, triggered_by, status, started_at,
               finished_at, NULL::integer, NULL::integer, error_message, NULL::jsonb, NULL::bigint
        FROM recent_errors
        UNION ALL
        SELECT 'latest_by_job', ord, NULL::bigint, job_name, NULL::text, status, started_at,
               finished_at, latency_ms, NULL::integer, error_message, result_payload, NULL::bigint
        FROM latest_by_job
        ORDER BY section, ord
        """,
        {"hours": int(hours)},
    )
    return _split_sections([dict(r) for r in rows])


def _scheduler_summary_from_bundle(bundle: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    latest_by_job = {
        str(row.get("job_name")): _project(row, _SCHED_LATEST_KEYS)
        for row in bundle.get("latest_by_job", [])
    }
    plan = []
    for job in list_jobs():
        last = latest_by_job.get(str(job.get("name"))) or {}
        payload = last.get("result_payload") if isinstance(last.get("result_payload"), dict) else {}
        plan.append(
            {
                **job,
                "last_status": last.get("status"),
                "last_started_at": last.get("started_at"),
                "last_finished_at": last.get("finished_at"),
                "last_latency_ms": last.get("latency_ms"),
                "last_skip_reason": payload.get("reason") if payload.get("skipped") else None,
                "last_result_summary": {
                    "queued": payload.get("queued"),
                    "skipped": payload.get("skipped"),
                    "reason": payload.get("reason"),
                    "target_trade_date": payload.get("target_trade_date"),
                    "missing_datasets": payload.get("missing_datasets"),
                    "stale_datasets": payload.get("stale_datasets"),
                },
            }
        )
    return {
        "status_counts": [
            {"status": row.get("status"), "count": row.get("cnt")} for row in bundle.get("status_counts", [])
        ],
        "recent_runs": [_project(row, _SCHED_RUN_KEYS) for row in bundle.get("recent_runs", [])],
        "recent_errors": [_project(row, _SCHED_ERROR_KEYS) for row in bundle.get("recent_errors", [])],
        "plan": sorted(plan, key=lambda item: (item.get("next_run_at") is None, item.get("next_run_at") or "", item.get("name") or "")),
    }


# OPS-PERF ②(2026-07-16):TTL 15s→env 可配默认 120s(冷重算 ~7s·15s 几乎恒撞冷)+
# stale-while-revalidate:命中返缓存·age 超 stale_after 时踢后台线程重算(用户不等 7s);
# in-flight 标记(Redis·短 TTL)防重算风暴;TTL 到期无访问 → 下次冷路径同步算(不可免)。
def _dashboard_ttl_seconds() -> int:
    return env_int("OPS_DASHBOARD_CACHE_TTL_SECONDS", 120)


def _dashboard_stale_after_seconds() -> int:
    return env_int("OPS_DASHBOARD_STALE_AFTER_SECONDS", 30)


def build_ops_dashboard(*, hours: int = 24, use_cache: bool = True) -> dict[str, Any]:
    bounded_hours = max(1, min(int(hours), 168))
    if not use_cache:
        return _build_ops_dashboard_uncached(hours=bounded_hours)
    key = cache_key("ops_dashboard", f"{bounded_hours}h")
    read = cache_get_json(key)
    if read.hit and isinstance(read.value, dict):
        _maybe_refresh_dashboard_in_background(key, bounded_hours, read.value.get("generated_at"))
        return read.value
    value = _build_ops_dashboard_uncached(hours=bounded_hours)
    cache_set_json(key, value, ttl_seconds=_dashboard_ttl_seconds())
    return value


def _maybe_refresh_dashboard_in_background(key: str, hours: int, generated_at: Any) -> None:
    try:
        generated = datetime.fromisoformat(str(generated_at)) if generated_at else None
    except ValueError:
        generated = None
    if generated is not None:
        age = (datetime.now(timezone.utc) - generated).total_seconds()
        if age < _dashboard_stale_after_seconds():
            return  # 够新鲜·不踢
    refreshing_key = f"{key}:refreshing"
    if cache_get_json(refreshing_key).hit:
        return  # 已有 in-flight 重算(标记短 TTL·卡死自愈)
    cache_set_json(refreshing_key, {"started_at": _utc_now()}, ttl_seconds=120)

    def _refresh() -> None:
        try:
            value = _build_ops_dashboard_uncached(hours=hours)
            cache_set_json(key, value, ttl_seconds=_dashboard_ttl_seconds())
        except Exception:  # noqa: BLE001 - 后台刷新失败不影响已返回的缓存
            logger.warning("ops dashboard background refresh failed", exc_info=True)

    threading.Thread(target=_refresh, name="ops-dashboard-swr", daemon=True).start()


def _dashboard_max_pairs(
    existing: set[str],
    reuse: dict[str, date | None],
    registry_latest: dict[str, date | None],
    gate_pairs: list[tuple[str, str]],
) -> dict[str, str]:
    """全库 MAX 批的表集:gate 表恒扫(gate latest 语义=表 MAX·不走 registry)+ 财务 4 表
    恒扫 + data_lag trade 缺口(★market 复用/registry 命中的表不进=免大表 MAX·优先级语义
    与旧逐表判定一致)。"""
    max_pairs: dict[str, str] = {}
    for table, col in gate_pairs:
        if table in existing:
            max_pairs[table] = col
    for _, _, table in _FINANCIAL_LAG_TABLES:
        if table in existing:
            max_pairs[table] = "end_date"
    lag_specs = [(ds, DATASET_TABLE[ds], "trade_date") for ds in DATASET_TABLE] + [
        ("adj_factors", "ts_adj_factors", "trade_date"),
        ("stock_fund_flow_daily", "ts_stock_fund_flows", "trade_date"),
        ("dragon_tiger_details", "ts_dragon_tiger_details", "trade_date"),
        ("factor_snapshots", "ts_factor_snapshots", "factor_date"),
    ]
    for dataset, table, col in lag_specs:
        if table in existing and table not in reuse and registry_latest.get(dataset) is None:
            max_pairs.setdefault(table, col)
    return max_pairs


def _dashboard_latest_dates_batch(pairs: list[tuple[str, str]]) -> dict[str, date | None]:
    """Read dashboard latest dates with an all-or-none DP2b summary fast path."""
    if not pairs:
        return {}

    recent_start = date.today() - timedelta(days=_DASHBOARD_LATEST_LOOKBACK_DAYS)
    safe_pairs: list[tuple[str, str]] = []
    latest: dict[str, date | None] = {}
    for table_name, date_col in pairs:
        table = require_table(table_name)
        column = require_column(table, date_col)
        if table not in latest:
            safe_pairs.append((table, column))
            latest[table] = None

    eligible_tables = [table for table, _ in safe_pairs if table in _COVERAGE_SUMMARY_LATEST_TABLES]
    trusted_summary = False
    if eligible_tables:
        try:
            summary_rows = _rows(
                """
                WITH requested(table_name, ord) AS (
                    SELECT requested.table_name, requested.ordinality::bigint
                    FROM unnest(CAST(:tables AS text[])) WITH ORDINALITY
                         AS requested(table_name, ordinality)
                ), ready AS (
                    SELECT requested.table_name, requested.ord
                    FROM requested
                    JOIN data_coverage_summary_state state
                      ON state.table_name = requested.table_name
                     AND state.status = 'READY'
                ), ready_gate AS (
                    SELECT (SELECT COUNT(*) FROM ready) =
                           (SELECT COUNT(*) FROM requested) AS all_ready
                )
                SELECT ready.table_name, MAX(summary.latest) AS latest
                FROM ready
                CROSS JOIN ready_gate
                LEFT JOIN data_coverage_summary summary
                  ON summary.table_name = ready.table_name
                WHERE ready_gate.all_ready
                GROUP BY ready.ord, ready.table_name
                ORDER BY ready.ord
                """,
                {"tables": eligible_tables},
            )
            returned_tables = [str(row.get("table_name")) for row in summary_rows]
            trusted_summary = returned_tables == eligible_tables
            if trusted_summary:
                for row in summary_rows:
                    value = row.get("latest")
                    latest[str(row["table_name"])] = value if isinstance(value, date) else None
        except Exception:  # noqa: BLE001 - summary failure must fall back to physical truth
            logger.warning("dashboard coverage-summary latest read failed; using physical fallback", exc_info=True)

    physical_pairs = [
        (table, column)
        for table, column in safe_pairs
        if not trusted_summary or table not in _COVERAGE_SUMMARY_LATEST_TABLES
    ]
    if not physical_pairs:
        return latest

    segments: list[str] = []
    bounded_pairs: list[tuple[str, str]] = []
    for table, column in physical_pairs:
        if table in _BOUNDED_LATEST_TABLES:
            bounded_pairs.append((table, column))
        if table in _TOP1_LATEST_TABLES:
            segments.append(
                f"SELECT '{table}' AS table_name,"
                f" (SELECT {column} FROM {table} WHERE {column} IS NOT NULL"
                f" AND {column} >= :recent_start"
                f" ORDER BY {column} DESC NULLS LAST LIMIT 1) AS latest"
            )
        elif table == "ts_dragon_tiger_details":
            segments.append(
                f"SELECT '{table}' AS table_name, MAX({column}) AS latest FROM {table}"
                f" WHERE {column} >= :recent_start"
            )
        else:
            segments.append(f"SELECT '{table}' AS table_name, MAX({column}) AS latest FROM {table}")
    physical_params = {"recent_start": recent_start} if bounded_pairs else None
    for row in _rows(" UNION ALL ".join(segments), physical_params):
        table = str(row.get("table_name"))
        if table not in latest:
            continue
        value = row.get("latest")
        latest[table] = value if isinstance(value, date) else None

    fallback_pairs = [
        (table, column)
        for table, column in bounded_pairs
        if latest[table] is None
    ]
    if fallback_pairs:
        fallback_segments: list[str] = []
        for table, column in fallback_pairs:
            if table in _TOP1_LATEST_TABLES:
                fallback_segments.append(
                    f"SELECT '{table}' AS table_name,"
                    f" (SELECT {column} FROM {table} WHERE {column} IS NOT NULL"
                    f" ORDER BY {column} DESC NULLS LAST LIMIT 1) AS latest"
                )
            else:
                fallback_segments.append(
                    f"SELECT '{table}' AS table_name, MAX({column}) AS latest FROM {table}"
                )
        for row in _rows(" UNION ALL ".join(fallback_segments)):
            table = str(row.get("table_name"))
            if table not in latest:
                continue
            value = row.get("latest")
            latest[table] = value if isinstance(value, date) else None
    return latest


def _dashboard_tables() -> list[str]:
    """exists 批的全表集(原 ~15 处散落 to_regclass)。"""
    tables = ["data_sync_units", "trade_calendar"]
    tables.extend(t for t, _ in _MARKET_BOUNDARY_TABLES)
    specs = dataset_specs()
    for _, dataset in DATA_QUALITY_GATE_DASHBOARD_DATASETS:
        tables.append(str(specs[dataset]["table"]))
    tables.extend(DATASET_TABLE.values())
    tables.extend(("ts_adj_factors", "ts_stock_fund_flows", "ts_dragon_tiger_details", "ts_factor_snapshots"))
    tables.extend(table for _, _, table in _FINANCIAL_LAG_TABLES)
    return list(dict.fromkeys(tables))


def _fetch_meta_bundle(tables: list[str]) -> dict[str, list[dict[str, Any]]]:
    """⑥收尾(a1):exists 批 + data_source_health 全行(小表)一条两段——
    原 tables_exist_batch 1 条 + system_health 直读 list_health 1 条 → 1 条。
    exists 段=tables_exist_batch 同判(to_regclass);source_health 段=list_health 原
    SELECT * 同序(ORDER BY category, source_key 进 ord);全臂显式 CAST(UNION 纪律)。
    挂时调用方回退纯 exists 批+classify 直读(异常态多查=先例同形·不扩大降级面)。"""
    rows = _rows(
        """
        SELECT 'exists' AS section, 0::bigint AS ord, t.tbl AS table_name,
               (to_regclass('public.' || t.tbl) IS NOT NULL) AS present,
               NULL::text AS source_key, NULL::text AS label, NULL::text AS category,
               NULL::text AS status, NULL::integer AS latency_ms, NULL::integer AS http_status,
               NULL::integer AS sample_size, NULL::text AS error_message, NULL::text AS endpoint,
               NULL::timestamptz AS last_success_at, NULL::timestamptz AS checked_at
        FROM unnest(CAST(:tables AS text[])) AS t(tbl)
        UNION ALL
        SELECT 'source_health', row_number() OVER (ORDER BY category, source_key),
               NULL::text, NULL::boolean,
               source_key, label, category, status, latency_ms, http_status, sample_size,
               error_message, endpoint, last_success_at, checked_at
        FROM data_source_health
        ORDER BY section, ord
        """,
        {"tables": [str(t) for t in tables]},
    )
    return _split_sections([dict(r) for r in rows])


def _build_ops_dashboard_uncached(*, hours: int = 24) -> dict[str, Any]:
    bounded_hours = max(1, min(int(hours), 168))
    now = datetime.now()
    specs = dataset_specs()
    gate_pairs = [
        (str(specs[dataset]["table"]), str(specs[dataset]["date_col"]))
        for _, dataset in DATA_QUALITY_GATE_DASHBOARD_DATASETS
    ]
    registry_keys = [*DATASET_TABLE.keys(), *_DATA_LAG_EXTRA_DATASETS]
    window_days = int(dq_config.DATA_QUALITY_DEFAULT_REQUIRED_WINDOW_DAYS)

    with ThreadPoolExecutor(max_workers=_DASHBOARD_QUERY_CONCURRENCY, thread_name_prefix="ops-dash") as pool:
        # 波1:无依赖查询(打包条各自独立·失败在组装层按 section 降级)
        f_runtime = pool.submit(config_service.get_system_tushare_runtime_config)
        f_meta = pool.submit(_fetch_meta_bundle, _dashboard_tables())
        f_task = pool.submit(_fetch_task_runs_bundle, bounded_hours)
        f_sync_jobs = pool.submit(_fetch_sync_jobs_bundle)
        f_progress = pool.submit(_fetch_sync_progress_bundle, bounded_hours)
        f_registry = pool.submit(_latest_ok_dataset_dates, registry_keys)
        f_calendar = pool.submit(_fetch_calendar_bundle, now, window_days)
        f_events = pool.submit(_fetch_events_bundle)
        f_job_runs = pool.submit(_fetch_job_runs_bundle, bounded_hours)
        # ⑥收尾(a2):RAWCAP 启用时 rawcap 双计数随 llm 打包带出(省 system_health 独立 1 条);
        # 关闭时 task_types=None → SQL 逐字原形(disabled 原径也零查=等价)
        rawcap_types = sorted(rawcap_cfg.LLM_RAW_CAPTURE_TASK_TYPES) if rawcap_cfg.LLM_RAW_CAPTURE_ENABLED else None
        # B-P1-8 ①d:latency 聚合随 llm 打包臂带出(metrics 段读口·llm_calls 已有 latency 不重复采)
        f_llm = pool.submit(
            llm_usage_budget_summary_with_rawcap,
            hours=bounded_hours,
            rawcap_task_types=rawcap_types,
            include_latency_agg=True,
        )
        f_heartbeats = pool.submit(worker_heartbeat_snapshot)

        runtime = f_runtime.result()  # 旧行为:tushare 配置读挂 = 整体 raise(不在 _section 内)
        # ⑥收尾(a1):meta 批=exists+data_source_health 一条;挂 → 回退纯 exists 批
        # (异常态多 1 条=日历包「缺值回退旧函数」同先例·不让 source_health 段拖垮 exists 面)
        source_rows: list[dict[str, Any]] | None = None
        try:
            meta_bundle = f_meta.result()
            existing: set[str] | None = {
                str(row.get("table_name")) for row in meta_bundle.get("exists", []) if row.get("present")
            }
            source_rows = meta_bundle.get("source_health", [])
        except Exception:  # noqa: BLE001 - meta 批挂 → 回退纯 exists;仍挂 → 依赖 section 各自降级
            logger.warning("dashboard meta bundle failed", exc_info=True)
            try:
                existing = {t for t, ok in tables_exist_batch(_dashboard_tables()).items() if ok}
            except Exception:  # noqa: BLE001
                logger.warning("dashboard tables-exist fallback failed", exc_info=True)
                existing = None

        # 波2:依赖 exists 批
        f_units = (
            pool.submit(_fetch_sync_units_bundle, bounded_hours)
            if existing is not None and "data_sync_units" in existing
            else None
        )

        # registry(data_lag 优先级第 2 层;挂 → 全 None 走 MAX 回退=更韧性·值仍等价)
        try:
            registry_latest = f_registry.result()
        except Exception:  # noqa: BLE001
            logger.warning("dashboard sync registry read failed", exc_info=True)
            registry_latest = {key: None for key in registry_keys}

        # ⑥收尾(b):market 依赖 registry(max 侧现成值)→ registry 结果后 submit;
        # registry 挂=全 None → market 原形子查询(韧性零损)
        f_market = pool.submit(_fetch_market_bundle, existing, registry_latest) if existing is not None else None

        # 日历包 → 两口径 target(data_lag=today_open·gate=closed 15:00 规则)+ expected
        try:
            calendar = f_calendar.result() if (existing is not None and "trade_calendar" in existing) else {}
        except Exception:  # noqa: BLE001 - 表缺/查询挂 → 空包·下方旧函数兜底(等价:旧逐处查询同挂同兜)
            calendar = {}
        lag_target = calendar.get("today_open") if isinstance(calendar.get("today_open"), date) else None
        if lag_target is None:
            # 日历包缺值(表缺/空表/查询挂)→ 旧函数兜底(内部含 weekday 推算回退·异常态多 1-2 条可接受)
            lag_target = _section(lambda: _latest_open_trade_date(), None)
        closed_target = _closed_trade_date_from_calendar(calendar, now)
        if closed_target is None:
            # 旧 gate 行为:trade_calendar 缺/空时 latest_closed_trade_date 内部 weekday 推算仍给值——
            # 兜底调旧函数保等价(异常态多查可接受)
            closed_target = _section(lambda: _latest_closed_trade_date(now), None)
        if closed_target == calendar.get("today_open"):
            expected = calendar.get("expected_today") or []
        elif closed_target == calendar.get("prev_open"):
            expected = calendar.get("expected_prev") or []
        else:
            expected = []
        if closed_target is not None and not expected:
            expected = _section(lambda: expected_open_trade_dates(end=closed_target, window_days=window_days), [])
        expected = [d for d in (expected or []) if isinstance(d, date)]

        # market 复用(第 1 层)
        market_bundle: dict[str, list[dict[str, Any]]] | None
        try:
            market_bundle = f_market.result() if f_market is not None else None
        except Exception:  # noqa: BLE001
            logger.warning("dashboard market bundle failed", exc_info=True)
            market_bundle = None
        reuse: dict[str, date | None] = {}
        if market_bundle is not None:
            for row in market_bundle.get("bounds", []):
                table_name = str(row.get("table_name"))
                if table_name == "ts_event_returns":
                    continue  # event_time=datetime·非 data_lag 表集
                reuse[table_name] = _as_date(row.get("latest_d"))

        # 波3:全库 MAX 批(gate 表恒扫 + 财务 4 表 + data_lag registry/reuse 覆盖不到的缺口)
        max_pairs = _dashboard_max_pairs(existing, reuse, registry_latest, gate_pairs) if existing is not None else {}
        try:
            max_map = _dashboard_latest_dates_batch(list(max_pairs.items())) if max_pairs else {}
            max_failed = False
        except Exception:  # noqa: BLE001
            logger.warning("dashboard max-dates batch failed", exc_info=True)
            max_map = {}
            max_failed = True

        # 波4:gate 批量(prefetched 注入共享不变量;anomaly 异常时回落原函数)
        def _gate_batch() -> list[dict[str, Any]]:
            if existing is None or max_failed:
                raise RuntimeError("dashboard prefetch unavailable for data quality gate")
            return assess_data_quality_batch(
                [dataset for _, dataset in DATA_QUALITY_GATE_DASHBOARD_DATASETS],
                check_anomaly=True,  # P1-a:dashboard/告警路 opt-in 物理 anomaly(save gate 路不开·零行为影响)
                now=now,
                prefetched={
                    "exists": {table: table in existing for table, _ in gate_pairs},
                    "latest": {table: max_map.get(table) for table, _ in gate_pairs},
                    "trade_target": closed_target,
                    "expected_dates": expected,
                },
            )

        f_gate = pool.submit(_gate_batch)

        rate_per_minute = int(runtime.get("rate_per_minute") or settings.tushare_rate_per_minute)
        min_interval = float(runtime.get("min_interval_seconds") if runtime.get("min_interval_seconds") is not None else settings.tushare_min_interval_seconds)
        parallel_workers = config_service.derive_system_tushare_parallel_workers(runtime, runtime.get("parallel_workers"))
        telemetry = get_tushare_runtime_telemetry()
        last_60 = telemetry.get("last_60s") or {}
        observed_rpm = float(last_60.get("estimated_rpm") or 0.0)
        utilization_pct = round(observed_rpm / max(rate_per_minute, 1) * 100, 2)

        task_bundle_error: Exception | None = None
        try:
            task_bundle = f_task.result()
        except Exception as exc:  # noqa: BLE001
            task_bundle = None
            task_bundle_error = exc

        def _tasks_section() -> dict[str, Any]:
            if task_bundle is None:
                raise task_bundle_error  # type: ignore[misc]
            return _task_summary_from_bundle(task_bundle)

        def _worker_section() -> dict[str, Any]:
            if task_bundle is None:
                raise task_bundle_error  # type: ignore[misc]
            return {"heartbeats": f_heartbeats.result(), "task_queue": _task_queue_from_bundle(task_bundle)}

        def _sync_section() -> dict[str, Any]:
            return _sync_summary_from_bundles(f_sync_jobs.result(), f_progress.result())

        def _units_section() -> dict[str, Any]:
            if existing is None:
                raise RuntimeError("dashboard tables-exist batch unavailable")
            if "data_sync_units" not in existing:
                return _sync_units_summary_from_bundle(None)
            return _sync_units_summary_from_bundle(f_units.result() if f_units is not None else None)

        def _market_section() -> dict[str, Any]:
            if existing is None or market_bundle is None:
                raise RuntimeError("dashboard market bundle unavailable")
            return _market_boundary_from_bundle(market_bundle, existing)

        def _data_lag_section() -> dict[str, Any]:
            if existing is None or max_failed:
                raise RuntimeError("dashboard prefetch unavailable for data lag")
            return _data_lag_summary_assemble(
                target=lag_target,
                registry_latest=registry_latest,
                reuse=reuse,
                max_map=max_map,
                existing=existing,
            )

        dashboard = {
            "generated_at": _utc_now(),
            "window_hours": bounded_hours,
            "cache_runtime": cache_runtime_status(),
            "startup_runtime": startup_runtime_status(),
            "tushare": {
                "configured": bool(runtime.get("enabled") and runtime.get("token") and runtime.get("api_url")),
                "source": runtime.get("source"),
                "api_url": runtime.get("api_url"),
                "rate_per_minute": rate_per_minute,
                "min_interval_seconds": min_interval,
                "effective_min_interval_seconds": round(60 / max(rate_per_minute, 1), 3) if min_interval <= 0 else min_interval,
                "parallel_workers": parallel_workers,
                "observed_rpm_last_60s": observed_rpm,
                "utilization_pct_last_60s": utilization_pct,
                "telemetry": telemetry,
            },
            "tasks": _section(_tasks_section, {"active": [], "status_counts": [], "type_counts": [], "recent_errors": [], "recent": []}),
            "worker": _section(
                _worker_section,
                {"heartbeats": {"active_count": 0, "workers": [], "redis_available": False}, "task_queue": {"queued_total": 0, "running_total": 0, "stale_queued_total": 0}},
            ),
            "sync": _section(_sync_section, {"active_jobs": [], "recent_jobs": [], "progress_counts": [], "recent_progress_errors": [], "recent_progress": []}),
            "sync_units": _section(_units_section, {"status_counts": [], "group_counts": [], "recent_errors": [], "recent": []}),
            "market": _section(_market_section, {"quote_min": None, "quote_max": None, "datasets": [], "table_counts": []}),
        }
        dashboard |= {
            "data_lag": _section(_data_lag_section, {"target_trade_date": None, "freshness_target_end_date": None, "rows": [], "stale_count": 0, "fail_count": 0}),
            "data_quality_gate": _section(lambda: _data_quality_gate_summary_from_batch(f_gate.result()), {"status": "missing", "rows": [], "stale_count": 0, "missing_count": 0}),
            "events": _section(lambda: _event_validation_summary_from_bundle(f_events.result()), {"status_counts": [], "by_event_date": [], "returns_by_horizon": []}),
            "scheduler": _section(lambda: _scheduler_summary_from_bundle(f_job_runs.result()), {"status_counts": [], "recent_runs": [], "recent_errors": [], "plan": []}),
            "llm_cost": _section(lambda: f_llm.result()[0], {"status": "UNKNOWN", "today": {}, "features": [], "recent_budget_exceeded": []}),
        }
        # ⑥收尾(a2):rawcap 计数随 llm 打包带出;llm 打包挂 → None → classify 内回退直读(异常态)
        try:
            rawcap_counts = f_llm.result()[1]
            llm_latency = f_llm.result()[2]
        except Exception:  # noqa: BLE001
            rawcap_counts = None
            llm_latency = None
        # B-P1-8 ②:metrics 段(additive·读 Redis 快照非 SQL·CONTRACT-FINAL 已登)
        dashboard["metrics"] = _section(
            lambda: _metrics_section(llm_latency),
            {"scope_note": "", "processes": [], "http": {"routes": []}, "worker": {"queues": [], "queue_delay": {}, "outcomes": {}}, "providers": {"hosts": []}, "cache": {"hits": 0, "misses": 0, "hit_rate": None}, "llm": {"task_types": []}},
        )
    dashboard["system_health"] = _section(
        lambda: _system_health_summary(dashboard, source_rows=source_rows, rawcap_counts=rawcap_counts),
        {"status": "WARN", "reasons": ["system_health:unknown"], "signals": {}},
    )
    return dashboard


def _metrics_section(llm_latency: list[dict[str, Any]] | None) -> dict[str, Any]:
    """B-P1-8 ②:metrics 段(additive·登 CONTRACT-FINAL)——读 Redis 进程快照合并
    (非 SQL·不进 dashboard SQL 预算)+ llm latency 聚合(随 llm 打包臂带出·①d)。
    ★诚实标注:进程生命周期内统计+重启清零(快照 TTL 自清=不见幽灵进程);无快照
    (Redis 挂/进程刚起未 flush)→ 空态+note(不 error 不装有数)。"""
    from src.infrastructure.metrics import merge_counter_series, merge_histogram_series, read_all_snapshots

    snapshots = read_all_snapshots()
    processes = [
        {
            "role": snap.get("role"),
            "pid": snap.get("pid"),
            "uptime_seconds": snap.get("uptime_seconds"),
            "flushed_at": snap.get("flushed_at"),
        }
        for snap in snapshots
    ]
    http_durations = merge_histogram_series(snapshots, "http_request_duration_ms")[:20]  # top-N by count
    responses = merge_counter_series(snapshots, "http_responses")
    status_by_route: dict[str, dict[str, int]] = {}
    for labels, value in responses.items():
        route = labels[0] if labels else "__unmatched__"
        klass = labels[1] if len(labels) > 1 else "?"
        status_by_route.setdefault(route, {})[klass] = status_by_route.get(route, {}).get(klass, 0) + value
    routes = [
        {
            "route": row["labels"][0] if row["labels"] else "__unmatched__",
            "method": row["labels"][1] if len(row["labels"]) > 1 else "?",
            "count": row["count"],
            "p50_ms": row["p50_ms"],
            "p95_ms": row["p95_ms"],
            "p99_ms": row["p99_ms"],
            "statuses": status_by_route.get(row["labels"][0] if row["labels"] else "__unmatched__", {}),
        }
        for row in http_durations
    ]
    queues = [
        {"queue": row["labels"][0] if row["labels"] else "?", "count": row["count"],
         "p50_ms": row["p50_ms"], "p95_ms": row["p95_ms"], "p99_ms": row["p99_ms"]}
        for row in merge_histogram_series(snapshots, "task_duration_ms")
    ]
    queue_delay = {
        (row["labels"][0] if row["labels"] else "?"): {"p50_ms": row["p50_ms"], "p95_ms": row["p95_ms"]}
        for row in merge_histogram_series(snapshots, "task_queue_delay_ms")
    }
    outcome_counts = merge_counter_series(snapshots, "task_outcomes")
    outcomes: dict[str, dict[str, int]] = {}
    for labels, value in outcome_counts.items():
        queue = labels[0] if labels else "?"
        outcomes.setdefault(queue, {})[labels[1] if len(labels) > 1 else "?"] = value
    hosts = [
        {"host": row["labels"][0] if row["labels"] else "?", "count": row["count"],
         "p50_ms": row["p50_ms"], "p95_ms": row["p95_ms"], "p99_ms": row["p99_ms"]}
        for row in merge_histogram_series(snapshots, "provider_request_duration_ms")
    ]
    cache_counts = merge_counter_series(snapshots, "cache_lookups")
    hits = sum(v for k, v in cache_counts.items() if k and k[0] == "hit")
    misses = sum(v for k, v in cache_counts.items() if k and k[0] == "miss")
    section: dict[str, Any] = {
        "scope_note": "进程生命周期内统计·重启清零·非持久时序(快照周期 flush·TTL 自清)",
        "processes": processes,
        "http": {"routes": routes},
        "worker": {"queues": queues, "queue_delay": queue_delay, "outcomes": outcomes},
        "providers": {"hosts": hosts, "segment_note": "同步基座无连接分段 hook·只记总时长(DNS/TTFB 不可得如实标)"},
        "cache": {
            "hits": hits,
            "misses": misses,
            "hit_rate": round(hits / (hits + misses), 4) if (hits + misses) else None,
        },
        "llm": {"task_types": llm_latency or []},
    }
    if not snapshots:
        section["note"] = "no process snapshots yet (redis unavailable or first flush pending)"
    return section


def _system_health_summary(
    dashboard: dict[str, Any],
    *,
    source_rows: list[dict[str, Any]] | None = None,
    rawcap_counts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """⑥收尾(a):两注入=meta 批带出的 data_source_health 全行(经 list_health 原逻辑组装)
    + llm 打包带出的 rawcap 计数 → classify 零直读;注入缺(打包挂/独立调用)→ classify
    内原直读径(异常态多查=先例同形)。"""
    from src.services.data_sync.data_source_health_service import list_health
    from src.services.ops.system_health_service import classify_system_health

    prefetched_source: dict[str, Any] | None = None
    if source_rows is not None:
        try:
            prefetched_source = list_health(prefetched_rows=source_rows)
        except Exception:  # noqa: BLE001 - 组装失败 → classify 内直读回退(不拖垮分类)
            logger.warning("dashboard source-health prefetch assemble failed", exc_info=True)
    return classify_system_health(
        dashboard,
        prefetched_source_health=prefetched_source,
        prefetched_rawcap_counts=rawcap_counts,
    )


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _utc_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()
