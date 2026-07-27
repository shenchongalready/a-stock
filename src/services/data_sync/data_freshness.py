from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, time as dtime, timedelta
from typing import Any

from src.infrastructure.postgres import fetch_all, fetch_val
from src.infrastructure.sql_identifiers import require_column, require_table
from src.services.market.market_backfill_service import DATASET_LABEL, DATASET_TABLE
from src.services.ops.table_stats_service import fast_table_summary


def rows(sql: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    return fetch_all(sql, params or {})


def scalar(sql: str, params: dict[str, Any] | None = None) -> Any:
    return fetch_val(sql, params or {})


def latest_ok_dataset_dates(datasets: Iterable[str]) -> dict[str, date | None]:
    """Read per-dataset latest successful sync date from the small progress registry.

    Missing datasets stay ``None`` so callers that require an all-of/common date
    cannot silently treat a partial registry as complete.
    """
    selected = list(dict.fromkeys(str(dataset) for dataset in datasets if dataset))
    result: dict[str, date | None] = {dataset: None for dataset in selected}
    if not selected:
        return result
    values = rows(
        """
        SELECT dataset, MAX(trade_date) AS latest_date
        FROM data_sync_progress
        WHERE status = 'OK'
          AND dataset = ANY(:datasets)
        GROUP BY dataset
        """,
        {"datasets": selected},
    )
    for row in values:
        dataset = str(row.get("dataset") or "")
        latest = row.get("latest_date")
        if dataset in result and isinstance(latest, date):
            result[dataset] = latest
    return result


def market_boundary() -> dict[str, Any]:
    datasets = rows(
        """
        SELECT dataset, MIN(trade_date) AS earliest, MAX(trade_date) AS latest, COUNT(*) AS progress_rows
        FROM data_sync_progress
        GROUP BY dataset
        ORDER BY dataset
        """
    )
    quote_summary = fast_table_summary(table="ts_daily_quotes", date_column="trade_date")
    table_counts = []
    for table_name, date_col in (
        ("ts_daily_quotes", "trade_date"),
        ("ts_daily_basic", "trade_date"),
        ("ts_stock_fund_flows", "trade_date"),
        ("ts_event_returns", "event_time"),
    ):
        summary = fast_table_summary(table=table_name, date_column=date_col)
        table_counts.append(
            {
                "table_name": table_name,
                "earliest": summary.get("earliest"),
                "latest": summary.get("latest"),
                "rows": summary.get("row_count"),
                "row_count_estimated": summary.get("row_count_estimated"),
            }
        )
    return {
        "quote_min": quote_summary.get("earliest"),
        "quote_max": quote_summary.get("latest"),
        "datasets": datasets,
        "table_counts": table_counts,
    }


def table_exists(table_name: str) -> bool:
    return bool(scalar("SELECT to_regclass(:table_name)", {"table_name": f"public.{table_name}"}))


def latest_table_date(table_name: str, date_col: str) -> date | None:
    if not table_exists(table_name):
        return None
    table = require_table(table_name)
    column = require_column(table, date_col)
    value = scalar(f"SELECT MAX({column}) FROM {table}")
    return value if isinstance(value, date) else None


def latest_open_trade_date(today: date | None = None) -> date | None:
    current = today or date.today()
    if table_exists("trade_calendar"):
        value = scalar(
            """
            SELECT MAX(cal_date)
            FROM trade_calendar
            WHERE cal_date <= :today AND COALESCE(is_open, 0) = 1
            """,
            {"today": current},
        )
        if isinstance(value, date):
            return value
    cursor = current
    for _ in range(10):
        if cursor.weekday() < 5:
            return cursor
        cursor -= timedelta(days=1)
    return None


_MARKET_CLOSE = dtime(15, 0)


def latest_closed_trade_date(now: datetime | None = None) -> date | None:
    """最新**已收盘**交易日(PREMARKET-DATE-SEMANTICS 三口径之 market_data_as_of):
    当日为开市日且已过 15:00 收盘 → 当日;否则严格早于当日的最近开市日。
    盘前 07:30 调用=上一交易日——修「拿报告日查数据=假 DEGRADED」与「抓取日冒充
    trade_date」两根因(latest_open_trade_date 含未收盘的当日·语义不同)。"""
    current = now or datetime.now()
    today_open = latest_open_trade_date(current.date())
    if today_open == current.date() and current.time() >= _MARKET_CLOSE:
        return today_open
    return latest_open_trade_date(current.date() - timedelta(days=1))


def lag_status(*, latest: date | None, target: date | None, warn_after_days: int = 0) -> tuple[str, str, int | None]:
    if latest is None:
        return "missing", "fail", None
    if target is None:
        return "unknown_target", "warn", None
    lag_days = max((target - latest).days, 0)
    if latest >= target:
        return "current", "ok", lag_days
    if lag_days <= max(int(warn_after_days), 0):
        return "slightly_lagging", "warn", lag_days
    return "lagging", "fail", lag_days


def expected_open_trade_dates(*, end: date | None, window_days: int) -> list[date]:
    if end is None:
        return []
    bounded_window = max(int(window_days), 1)
    if table_exists("trade_calendar"):
        values = rows(
            """
            SELECT cal_date
            FROM trade_calendar
            WHERE cal_date <= :end_date AND COALESCE(is_open, 0) = 1
            ORDER BY cal_date DESC
            LIMIT :limit
            """,
            {"end_date": end, "limit": bounded_window},
        )
        dates = [row.get("cal_date") for row in values if isinstance(row.get("cal_date"), date)]
        return sorted(dates)
    cursor = end
    dates: list[date] = []
    for _ in range(bounded_window * 3):
        if cursor.weekday() < 5:
            dates.append(cursor)
            if len(dates) >= bounded_window:
                break
        cursor -= timedelta(days=1)
    return sorted(dates)


def dataset_specs() -> dict[str, dict[str, Any]]:
    specs = {
        dataset: {
            "dataset": dataset,
            "label": DATASET_LABEL.get(dataset, dataset),
            "table": table,
            "date_col": "trade_date",
            "target_kind": "trade",
            "next_action": "market.incremental_sync",
        }
        for dataset, table in DATASET_TABLE.items()
    }
    specs.update(
        {
            "adj_factors": {
                "dataset": "adj_factors",
                "label": "复权因子",
                "table": "ts_adj_factors",
                "date_col": "trade_date",
                "target_kind": "trade",
                "next_action": "market.adj_factor_backfill",
            },
            "stock_fund_flow_daily": {
                "dataset": "stock_fund_flow_daily",
                "label": "日级资金流",
                "table": "ts_stock_fund_flows",
                "date_col": "trade_date",
                "target_kind": "trade",
                "next_action": "market.signal_backfill",
            },
            "dragon_tiger_details": {
                "dataset": "dragon_tiger_details",
                "label": "龙虎榜明细",
                "table": "ts_dragon_tiger_details",
                "date_col": "trade_date",
                "target_kind": "trade",
                "next_action": "market.signal_backfill",
            },
            "factor_snapshots": {
                "dataset": "factor_snapshots",
                "label": "因子快照",
                "table": "ts_factor_snapshots",
                "date_col": "factor_date",
                "target_kind": "trade",
                "next_action": "factor.history_backfill",
            },
            "financial_indicators": {
                "dataset": "financial_indicators",
                "label": "财务指标",
                "table": "financial_indicators",
                "date_col": "end_date",
                "target_kind": "financial",
                "next_action": "fundamental.incremental_sync",
            },
            "income_statements": {
                "dataset": "income_statements",
                "label": "利润表",
                "table": "income_statements",
                "date_col": "end_date",
                "target_kind": "financial",
                "next_action": "fundamental.incremental_sync",
            },
            "balance_sheets": {
                "dataset": "balance_sheets",
                "label": "资产负债表",
                "table": "balance_sheets",
                "date_col": "end_date",
                "target_kind": "financial",
                "next_action": "fundamental.incremental_sync",
            },
            "cashflow_statements": {
                "dataset": "cashflow_statements",
                "label": "现金流量表",
                "table": "cashflow_statements",
                "date_col": "end_date",
                "target_kind": "financial",
                "next_action": "fundamental.incremental_sync",
            },
        }
    )
    return specs
