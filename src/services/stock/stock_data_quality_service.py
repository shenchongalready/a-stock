from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import text

from src.config import scoring_constants as scoring
from src.infrastructure.postgres import session_scope
from src.services.data_sync.data_coverage_summary_service import (
    PROBE_TABLE_TO_HYPERTABLE,
    read_coverage_summary,
)
from src.services.stock.stock_metadata_service import get_stock_metadata
from src.utils.coercion import date_string as _date_str
from src.utils.coercion import parse_date as _parse_date


# 修复车 F-004:data_coverage_summary 为日度 off-peak 刷新(见 data_coverage_summary_service),
# 刷新龄 > 2 天 = summary 自身过期——staleness 判定仍保守成立(summary 只会显旧不会显新),
# 但降级理由须如实标注「摘要未刷新可能夸大过旧」,不把 summary 停摆误报成数据停摆。
SUMMARY_STALE_AFTER_DAYS = 2

TABLES: list[dict[str, Any]] = [
    {"key": "daily_quotes", "label": "日线行情", "table": "daily_quotes", "date_col": "trade_date", "max_ok_days": 7, "max_warn_days": 30, "need": "价格、均线、动量、事件验证"},
    {"key": "daily_basic", "label": "每日指标", "table": "daily_basic", "date_col": "trade_date", "max_ok_days": 7, "max_warn_days": 30, "need": "PE/PB/PS、换手率、市值、估值分位"},
    {"key": "adj_factors", "label": "复权因子", "table": "adj_factors", "date_col": "trade_date", "max_ok_days": 15, "max_warn_days": 60, "need": "前复权价格、分红除权校正"},
    {"key": "financial_indicators", "label": "财务指标", "table": "financial_indicators", "date_col": "end_date", "max_ok_days": 220, "max_warn_days": 420, "need": "ROE、利润率、资产负债率"},
    {"key": "income_statements", "label": "利润表", "table": "income_statements", "date_col": "end_date", "max_ok_days": 220, "max_warn_days": 420, "need": "收入、利润、成长"},
    {"key": "balance_sheets", "label": "资产负债表", "table": "balance_sheets", "date_col": "end_date", "max_ok_days": 220, "max_warn_days": 420, "need": "资产、负债、权益、杠杆"},
    {"key": "cashflow_statements", "label": "现金流量表", "table": "cashflow_statements", "date_col": "end_date", "max_ok_days": 220, "max_warn_days": 420, "need": "经营现金流、自由现金流"},
    {"key": "news_events", "label": "新闻/公告原文", "table": "news_events", "date_col": "published_at", "max_ok_days": 30, "max_warn_days": 90, "need": "事件抽取、新闻流、报告催化"},
    # DM-4 P1-③: 探针对象统一为现行 event_stock_impacts(写入方所在);旧名 event_a_share_impacts 已 superseded 且应用层零写入。
    {"key": "event_stock_impacts", "label": "事件映射/验证", "table": "event_stock_impacts", "date_col": "created_at", "max_ok_days": 30, "max_warn_days": 90, "need": "事件因子、市场验证"},
    {"key": "announcement_insights", "label": "公告解析", "table": "announcement_insights", "date_col": "parsed_at", "max_ok_days": 90, "max_warn_days": 180, "need": "公告摘要、关键指标、风险点"},
]


def stock_data_quality(ts_code: str, prefetched: dict[str, Any] | None = None) -> dict[str, Any]:
    """DP-P0-1 ②(2026-07-17):prefetched 注入(scan 批量预取传入·11 查询/股 → 0)——
    {"metadata": dict, "coverage_rows": {display_table: row}, "aggregate_rows": {key: row}};
    None(单股端点)=原径自载。★PENDING 态(契约④):行情三表覆盖摘要缓存 miss(未物化)
    原被读成 FAIL "no data"(缓存缺≠数据缺=谎)→ 改 status=PENDING(不参与评分/不进
    blocking·调用方据此返 pending+异步刷新)。"""
    code = ts_code.upper()
    if prefetched is not None:
        basic = prefetched.get("metadata") or {}
    else:
        basic = get_stock_metadata(code) or {}

    items = [_coverage_item(code, spec, prefetched=prefetched) for spec in TABLES]
    pending = [item for item in items if item["status"] == "PENDING"]
    scored_items = [item for item in items if item["status"] != "PENDING"]
    ok = sum(1 for item in scored_items if item["status"] == "OK")
    warn = sum(1 for item in scored_items if item["status"] == "WARN")
    fail = sum(1 for item in scored_items if item["status"] == "FAIL")
    missing = [item for item in scored_items if item["status"] == "FAIL"]
    stale = [item for item in scored_items if item["status"] == "WARN"]
    score = (
        round(
            (ok * scoring.STOCK_DATA_QUALITY_OK_WEIGHT + warn * scoring.STOCK_DATA_QUALITY_WARN_WEIGHT)
            / len(scored_items)
            * scoring.STOCK_DATA_QUALITY_SCORE_SCALE,
            2,
        )
        if scored_items
        else 0
    )
    grade = _quality_grade(score)
    summary = {
        "ok": ok,
        "warn": warn,
        "fail": fail,
        "missing_keys": [item["key"] for item in missing],
        "stale_keys": [item["key"] for item in stale],
    }
    if pending:
        summary["pending_keys"] = [item["key"] for item in pending]  # additive·无 pending 不背键
    return {
        "ts_code": code,
        "name": basic.get("name"),
        "industry": basic.get("industry"),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "score": score,
        "grade": grade,
        "summary": summary,
        "items": items,
        "recommended_actions": _recommended_actions(missing, stale),
    }


_AGGREGATE_DISPLAY_TABLE = {
    "financial_indicators": "financial_indicators",
    "income_statements": "income_statements",
    "balance_sheets": "balance_sheets",
    "cashflow_statements": "cashflow_statements",
    "news_events": "news_articles/news_stock_links",
    "event_stock_impacts": "event_stock_impacts",
    "announcement_insights": "announcement_insights",
}


def load_quality_prefetch_batch(codes: list[str]) -> dict[str, dict[str, Any]]:
    """DP-P0-1 ②:scan 全标的集批量预取(9 条批量替 11 查询/股×N)。
    每条 GROUP BY 行与单股聚合行同值(等价);无行 code=组装 {}(row_count None→count 0
    =单股聚合 COUNT=0 行同判);coverage summary 批量行 miss=None(PENDING 语义与单股同)。
    失败上抛=调用方回退逐股自载(graceful)。返回 {code: prefetched}。"""
    from src.infrastructure.postgres import fetch_all
    from src.services.data_sync.data_coverage_summary_service import COVERAGE_TABLES
    from src.services.stock.stock_metadata_service import get_stock_metadata_map

    normalized = sorted({str(c).upper() for c in codes if c})
    if not normalized:
        return {}
    metadata_map = get_stock_metadata_map(normalized)
    coverage_rows = fetch_all(
        """
        SELECT table_name, ts_code, row_count, earliest, latest, updated_at
        FROM data_coverage_summary
        WHERE ts_code = ANY(:codes) AND table_name = ANY(:tables)
        """,
        {"codes": normalized, "tables": sorted(COVERAGE_TABLES)},
    )
    coverage_by_code: dict[str, dict[str, Any]] = {}
    for row in coverage_rows:
        coverage_by_code.setdefault(str(row["ts_code"]), {})[str(row["table_name"])] = dict(row)

    aggregate_by_code: dict[str, dict[str, Any]] = {}

    def _collect(key: str, sql: str) -> None:
        for row in fetch_all(sql, {"codes": normalized}):
            aggregate_by_code.setdefault(str(row["ts_code"]), {})[key] = dict(row)

    for table in ("financial_indicators", "income_statements", "balance_sheets", "cashflow_statements"):
        _collect(
            table,
            f"""
            SELECT ts_code, COUNT(*) AS row_count, MIN(end_date) AS earliest, MAX(end_date) AS latest
            FROM {table}
            WHERE ts_code = ANY(:codes)
            GROUP BY ts_code
            """,
        )
    _collect(
        "news_events",
        """
        SELECT sl.ts_code, COUNT(*) AS row_count, MIN(a.published_at) AS earliest, MAX(a.published_at) AS latest
        FROM news_articles a
        JOIN news_stock_links sl ON sl.news_id = a.id
        WHERE sl.ts_code = ANY(:codes)
        GROUP BY sl.ts_code
        """,
    )
    _collect(
        "event_stock_impacts",
        """
        SELECT i.ts_code, COUNT(*) AS row_count, MIN(i.created_at) AS earliest, MAX(i.created_at) AS latest
        FROM event_stock_impacts i
        WHERE i.ts_code = ANY(:codes)
        GROUP BY i.ts_code
        """,
    )
    _collect(
        "announcement_insights",
        """
        SELECT ts_code, COUNT(*) AS row_count, MIN(parsed_at) AS earliest, MAX(parsed_at) AS latest
        FROM announcement_insights
        WHERE ts_code = ANY(:codes)
        GROUP BY ts_code
        """,
    )
    return {
        code: {
            "metadata": metadata_map.get(code) or {},
            "coverage_rows": coverage_by_code.get(code, {}),
            "aggregate_rows": aggregate_by_code.get(code, {}),
        }
        for code in normalized
    }


def _quality_grade(score: float) -> str:
    if score >= scoring.STOCK_DATA_QUALITY_GRADE_A_CUTOFF:
        return "A"
    if score >= scoring.STOCK_DATA_QUALITY_GRADE_B_CUTOFF:
        return "B"
    if score >= scoring.STOCK_DATA_QUALITY_GRADE_C_CUTOFF:
        return "C"
    return "D"


def _coverage_item(ts_code: str, spec: dict[str, Any], prefetched: dict[str, Any] | None = None) -> dict[str, Any]:
    table = spec["table"]
    if table in PROBE_TABLE_TO_HYPERTABLE:
        # PA-5-1-redo: read the materialized per-code coverage summary instead of
        # scanning the hypertable per request. TimescaleDB locks ALL chunks + indexes
        # at planning time (DM-3 lock blowup, pg_locks=7969, independent of WHERE) — so
        # the old COUNT(*)/MIN/MAX probe撞 max_locks_per_transaction. The summary is
        # refreshed off-peak after the daily sync chain; for the same data its
        # row_count/earliest/latest are byte-identical to the old COUNT(*) probe.
        # DP-P0-1:summary miss(未物化)不再读成 FAIL "no data"(缓存缺≠数据缺)→ PENDING。
        display_table = PROBE_TABLE_TO_HYPERTABLE[table]
        if prefetched is not None:
            row = (prefetched.get("coverage_rows") or {}).get(display_table)
        else:
            row = read_coverage_summary(display_table, ts_code)
        if row is None:
            return {
                "key": spec["key"],
                "label": spec["label"],
                "table": display_table,
                "need": spec["need"],
                "row_count": None,
                "earliest": None,
                "latest": None,
                "age_days": None,
                "status": "PENDING",
                "reason": "覆盖摘要未物化(缓存缺·非数据缺),已排队异步刷新,稍后重查。",
                "summary_refreshed_at": None,
            }
    elif prefetched is not None:
        row = (prefetched.get("aggregate_rows") or {}).get(spec["key"]) or {}
        display_table = _AGGREGATE_DISPLAY_TABLE[spec["key"]]
    else:
        if table in {"financial_indicators", "income_statements", "balance_sheets", "cashflow_statements"}:
            sql = f"""
                SELECT COUNT(*) AS row_count,
                       MIN(end_date) AS earliest,
                       MAX(end_date) AS latest
                FROM {table}
                WHERE ts_code = :ts_code
            """
            display_table = table
        elif table == "news_events":
            sql = """
                SELECT COUNT(*) AS row_count,
                       MIN(a.published_at) AS earliest,
                       MAX(a.published_at) AS latest
                FROM news_articles a
                JOIN news_stock_links sl ON sl.news_id = a.id
                WHERE sl.ts_code = :ts_code
            """
            display_table = "news_articles/news_stock_links"
        elif table == "event_stock_impacts":
            sql = """
                SELECT COUNT(*) AS row_count,
                       MIN(i.created_at) AS earliest,
                       MAX(i.created_at) AS latest
                FROM event_stock_impacts i
                WHERE i.ts_code = :ts_code
            """
            display_table = "event_stock_impacts"
        else:
            sql = """
                SELECT COUNT(*) AS row_count,
                       MIN(parsed_at) AS earliest,
                       MAX(parsed_at) AS latest
                FROM announcement_insights
                WHERE ts_code = :ts_code
            """
            display_table = "announcement_insights"
        with session_scope() as session:
            row = dict(session.execute(text(sql), {"ts_code": ts_code}).mappings().one())
    latest = _parse_date(row.get("latest"))
    age_days = (date.today() - latest).days if latest else None
    count = int(row.get("row_count") or 0)
    status = _status(count=count, age_days=age_days, ok=spec["max_ok_days"], warn=spec["max_warn_days"])
    reason = _reason(status=status, count=count, age_days=age_days, spec=spec)
    # 修复车 F-004:summary 自身刷新龄纳入降级理由(仅 summary 路径有 updated_at)。
    summary_refreshed = _parse_date(row.get("updated_at"))
    summary_age_days = (date.today() - summary_refreshed).days if summary_refreshed else None
    if (
        status in ("WARN", "FAIL")
        and summary_age_days is not None
        and summary_age_days > SUMMARY_STALE_AFTER_DAYS
    ):
        reason += f"(注意:覆盖摘要自身已 {summary_age_days} 天未刷新,过旧程度可能被夸大,建议先刷新 data_coverage_summary 再判)"
    return {
        "key": spec["key"],
        "label": spec["label"],
        "table": display_table,
        "need": spec["need"],
        "row_count": count,
        "earliest": _date_str(row.get("earliest")),
        "latest": _date_str(row.get("latest")),
        "age_days": age_days,
        "status": status,
        "reason": reason,
        "summary_refreshed_at": _date_str(row.get("updated_at")),
    }


def _status(*, count: int, age_days: int | None, ok: int, warn: int) -> str:
    if count <= 0:
        return "FAIL"
    if age_days is None:
        return "WARN"
    if age_days <= ok:
        return "OK"
    if age_days <= warn:
        return "WARN"
    return "FAIL"


def _reason(*, status: str, count: int, age_days: int | None, spec: dict[str, Any]) -> str:
    if count <= 0:
        return f"没有本地数据，会影响{spec['need']}。"
    if age_days is None:
        return "有数据但无法识别最新日期。"
    if status == "OK":
        return f"覆盖正常，最新数据距今 {age_days} 天。"
    if status == "WARN":
        return f"数据偏旧，最新数据距今 {age_days} 天。"
    return f"数据明显过旧，最新数据距今 {age_days} 天。"


def _recommended_actions(missing: list[dict[str, Any]], stale: list[dict[str, Any]]) -> list[dict[str, str]]:
    action_map = {
        "daily_quotes": "sync_daily_quotes",
        "daily_basic": "sync_daily_basic",
        "adj_factors": "sync_adj_factor",
        "financial_indicators": "sync_financial_indicator",
        "income_statements": "sync_income",
        "balance_sheets": "sync_balance_sheet",
        "cashflow_statements": "sync_cashflow",
        "news_events": "sync_stock_news",
        "event_stock_impacts": "run_event_extraction_and_validation",
        "announcement_insights": "backfill_announcement_insights",
    }
    out: list[dict[str, str]] = []
    for item in missing + stale:
        action = action_map.get(item["key"])
        if action:
            out.append({"key": item["key"], "label": item["label"], "action": action, "reason": item["reason"]})
    return out
