"""market_backfill 共享基座（CONSOLIDATE T2-SLIMMING GFS-R1 拆分）。

imports + dataset 配置 + 强制/coercion helpers。其余 parts 子模块 `from ...common import *`
取这些；行为逐字搬自原 market_backfill_service.py，零逻辑改。
"""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor, TimeoutError, as_completed
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Callable, Iterable

from sqlalchemy import text

from src.config.settings import settings
from src.infrastructure.postgres import execute as pg_execute
from src.infrastructure.postgres import fetch_all as pg_fetch_all
from src.infrastructure.postgres import fetch_one_returning, session_scope
from src.infrastructure.sql_identifiers import require_columns, require_table
from src.repositories.timescale_historical_quote_write_mixin import IncompleteMarketSnapshotError
from src.repositories.timescale_store import TimescaleHistoricalStore
from src.services.ops import config_service
from src.services.ops.table_stats_service import fast_table_summary
from src.infrastructure.tushare_client import TushareClient, TushareClientError, TushareCooldownError
from src.services.market.fund_flow_unified_service import normalize_tushare_moneyflow_row

logger = logging.getLogger(__name__)
_TIMESCALE_STORE = TimescaleHistoricalStore()

DATASETS = ("daily", "daily_basic", "fund_daily")
DATASET_TABLE = {
    "daily": "ts_daily_quotes",
    "daily_basic": "ts_daily_basic",
    "fund_daily": "fund_daily",
    "adj_factors": "ts_adj_factors",
    "stk_limit": "ts_daily_limits",
    "stock_fund_flow_daily": "ts_stock_fund_flows",
}
DATASET_LABEL = {
    "daily": "A 股日线",
    "daily_basic": "A 股每日指标",
    "fund_daily": "ETF 日线",
    "adj_factors": "复权因子",
    "stk_limit": "涨跌停价",
    "stock_fund_flow_daily": "日级资金流",
}
DATASET_MIN_ROWS = {
    "daily": 3000,
    "daily_basic": 3000,
    "fund_daily": 500,
    "adj_factors": 3000,
    "stk_limit": 3000,
    "stock_fund_flow_daily": 2500,
}

# 同时并发 fetch 的 worker 上限。中转站偶发限流 + 网络抖动，3 个并发是稳健平衡：
# 一天 3 个数据集刚好一一对应，不会让中转站感到突发压力，且失败重试代价低。
_MAX_WORKERS = 3


def fetch_all_dict(query: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
    sql, bound = _translate_positional_sql(query, params or [])
    return pg_fetch_all(sql, bound)


def fetch_one_dict(query: str, params: list[Any] | None = None) -> dict[str, Any] | None:
    rows = fetch_all_dict(query, params or [])
    return rows[0] if rows else None


def _parallel_workers() -> int:
    return config_service.get_system_tushare_parallel_workers(_MAX_WORKERS)


def _to_date(v: Any) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, date):
        return v
    s = str(v)
    for fmt in ("%Y%m%d", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _to_dec(v: Any) -> Decimal | None:
    if v in (None, ""):
        return None
    try:
        return Decimal(str(v))
    except Exception:  # noqa: BLE001
        return None


def _translate_positional_sql(query: str, params: list[Any]) -> tuple[str, dict[str, Any]]:
    sql = query
    bound: dict[str, Any] = {}
    for idx, value in enumerate(params):
        key = f"p{idx}"
        sql = sql.replace("?", f":{key}", 1)
        bound[key] = value
    return sql, bound


__all__ = [
    # stdlib / 3rd-party re-exports（子模块经 * 取用）
    "logging", "threading", "ThreadPoolExecutor", "TimeoutError", "as_completed",
    "date", "datetime", "timedelta", "Decimal", "Any", "Callable", "Iterable", "text",
    # infra / service re-exports
    "settings", "pg_execute", "pg_fetch_all", "fetch_one_returning", "session_scope",
    "require_columns", "require_table", "IncompleteMarketSnapshotError",
    "TimescaleHistoricalStore", "config_service",
    "fast_table_summary", "TushareClient", "TushareClientError", "TushareCooldownError",
    "normalize_tushare_moneyflow_row",
    # module-level config / helpers
    "logger", "_TIMESCALE_STORE", "DATASETS", "DATASET_TABLE", "DATASET_LABEL",
    "DATASET_MIN_ROWS", "_MAX_WORKERS", "fetch_all_dict", "fetch_one_dict",
    "_parallel_workers", "_to_date", "_to_dec", "_translate_positional_sql",
]
