from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Iterable

from src.infrastructure.postgres import fetch_all, fetch_one
from src.infrastructure.sql_identifiers import require_table
from src.services.market.market_backfill_service import DATASET_TABLE, sync_trade_calendar

CORE_MARKET_DATASETS = ("daily", "daily_basic", "fund_daily")
POSTMARKET_ENRICHMENT_DATASETS = ("adj_factors", "stk_limit", "stock_fund_flow_daily")


def build_postmarket_incremental_decision(
    *,
    now: datetime | None = None,
    min_sync_hour: int = 20,
    days_back: int = 10,
    datasets: Iterable[str] | None = None,
    exchange: str = "SSE",
) -> dict[str, Any]:
    """Decide whether the post-market daily data sync should be queued.

    ADJ-T0 ⑤(2026-07-15 增补裁定):target=**当日**(`lag_days=0`·Tushare daily 15-16 点
    入库·20:00 稳)——原默认 lag_days=1 是整条盘后链 T-1 的源头;Tushare 迟到时当日拉空
    (synced 0 诚实)·catchup 兜。The scheduler gates by real trade calendar + a
    configurable evening hour, then only queues datasets whose local max
    trade_date has not reached the target.
    """
    current = now or datetime.now()
    ds_list = _normalize_datasets(datasets)
    target = _latest_closed_trade_date(current.date(), exchange=exchange, lag_days=0)
    latest = latest_dataset_dates(ds_list)

    base = {
        "kind": "postmarket_incremental_sync",
        "now": current.isoformat(timespec="seconds"),
        "min_sync_hour": int(min_sync_hour),
        "exchange": exchange,
        "datasets": ds_list,
        "latest": {key: _date_str(value) for key, value in latest.items()},
        "target_trade_date": _date_str(target),
    }
    if target is None:
        return {**base, "should_queue": False, "reason": "not_open_trade_day"}
    if current.hour < int(min_sync_hour):
        return {**base, "should_queue": False, "reason": "before_evening_data_window"}

    missing = [key for key in ds_list if latest.get(key) is None or latest[key] < target]
    if not missing:
        return {**base, "should_queue": False, "reason": "already_synced"}

    known_latest = [latest[key] for key in missing if latest.get(key) is not None]
    start = (min(known_latest) + timedelta(days=1)) if known_latest else target
    missing_trade_dates = _open_trade_dates(start, target, exchange=exchange)
    needed_days_back = _days_back_for_range(start, target)
    payload = {
        "days_back": max(int(days_back), needed_days_back, 1),
        "datasets": missing,
        "end_date": target.isoformat(),
    }
    return {
        **base,
        "should_queue": True,
        "reason": "local_dataset_lag",
        "missing_datasets": missing,
        "missing_trade_dates": [_date_str(item) for item in missing_trade_dates],
        "payload": payload,
        "idempotency_suffix": f"{target.isoformat()}:{','.join(missing)}:{payload['days_back']}",
    }


def build_postmarket_followup_decision(
    *,
    now: datetime | None = None,
    min_ready_hour: int = 20,
    required_datasets: Iterable[str] | None = None,
    exchange: str = "SSE",
) -> dict[str, Any]:
    """Gate downstream post-market jobs——ADJ-T0 ⑥(2026-07-15 增补裁定):target **跟数据
    非跟日历** = min(required datasets 本地 latest)(最新已同步收盘交易日)。

    失败模式自愈(幂等键按目标日·不丢日不重日):正常晚=⑤修后 20:00 quote 推当日 →
    21:00 研究链跑**当日**(T+1 提前到 T 当晚);Tushare 迟到晚=数据停昨日 → target=昨日·
    幂等键与昨晚同 → create_task_run 幂等去重=诚实跳过不重跑;catchup 补数后(worker 常
    延至次日=「次日补跑」)该日研究由 catchup 计划的 factor/event catchup action 按目标日
    幂等键补齐——gate 不再因日历卡死,去重全责在幂等键。"""
    current = now or datetime.now()
    required = _normalize_datasets(required_datasets or ("daily",))
    latest = latest_dataset_dates(required)
    values = [value for value in latest.values() if value is not None]
    target = min(values) if len(values) == len(required) else None
    base = {
        "kind": "postmarket_followup_gate",
        "now": current.isoformat(timespec="seconds"),
        "min_ready_hour": int(min_ready_hour),
        "exchange": exchange,
        "required_datasets": required,
        "latest": {key: _date_str(value) for key, value in latest.items()},
        "target_trade_date": _date_str(target),
    }
    if target is None:
        missing = [key for key in required if latest.get(key) is None]
        return {**base, "should_queue": False, "reason": "required_market_data_missing", "stale_datasets": missing}
    if current.hour < int(min_ready_hour):
        return {**base, "should_queue": False, "reason": "before_ready_window"}
    return {**base, "should_queue": True, "reason": "ready", "idempotency_suffix": target.isoformat()}


def build_morning_adj_factor_decision(
    *,
    now: datetime | None = None,
    exchange: str = "SSE",
) -> dict[str, Any]:
    """ADJ-T0 ①(2026-07-15·台账「adj_factors 滞后根因探针」裁定):交易日晨同步
    adj_factors·target=**当日**(Tushare 盘前 09:15-09:20 即有·文档+真拉实证)——
    不继承 daily 的 lag_days=1 gate(根因:enrichment 继承核心 job T-1 目标日·
    「跑成功≠跑对日」);非交易日跳过;已到当日则 already_synced 幂等。"""
    current = now or datetime.now()
    target = _today_trade_date(current.date(), exchange=exchange)
    latest = latest_dataset_dates(("adj_factors",))
    base = {
        "kind": "morning_adj_factor_sync",
        "now": current.isoformat(timespec="seconds"),
        "exchange": exchange,
        "latest": {key: _date_str(value) for key, value in latest.items()},
        "target_trade_date": _date_str(target),
    }
    if target is None:
        return {**base, "should_queue": False, "reason": "not_open_trade_day"}
    current_latest = latest.get("adj_factors")
    if current_latest is not None and current_latest >= target:
        return {**base, "should_queue": False, "reason": "already_synced"}
    start = (current_latest + timedelta(days=1)) if current_latest is not None else target
    days_back = max(1, _days_back_for_range(start, target))
    payload = {
        "days_back": days_back,
        "datasets": ["adj_factors"],
        "end_date": target.isoformat(),
    }
    return {
        **base,
        "should_queue": True,
        "reason": "morning_adj_factor_t0",
        "payload": payload,
        "idempotency_suffix": f"{target.isoformat()}:{days_back}",
    }


def build_postmarket_enrichment_decision(
    *,
    now: datetime | None = None,
    min_ready_hour: int = 20,
    days_back_limit: int = 10,
    datasets: Iterable[str] | None = None,
    exchange: str = "SSE",
) -> dict[str, Any]:
    """Queue post-market enrichments(20:30 当日补偿轮)。

    ADJ-T0 ②(2026-07-15 裁定):target=**当前 open trade date**(`lag_days=0` 日历口径)——
    原 `min(core_latest)` 会继承 20:00 核心 job 的 T-1 目标日(根因实证:07-14 task 3293
    end_date=07-13 succeeded=「跑成功≠跑对日」)。days_back 补偿逻辑保留;组内
    stk_limit/stock_fund_flow_daily 当日可得性归真核门(若某数据集当日不可得=当日空转
    一次·次日按 missing 补·无死缺口·真核不过再拆组);core_latest 保留为观测字段。
    """
    current = now or datetime.now()
    enrichments = _normalize_enrichment_datasets(datasets)
    core_latest = latest_dataset_dates(("daily", "daily_basic"))
    target = _latest_closed_trade_date(current.date(), exchange=exchange, lag_days=0)
    enrichment_latest = latest_dataset_dates(enrichments)
    base = {
        "kind": "postmarket_enrichment_sync",
        "now": current.isoformat(timespec="seconds"),
        "min_ready_hour": int(min_ready_hour),
        "datasets": enrichments,
        "core_latest": {key: _date_str(value) for key, value in core_latest.items()},
        "latest": {key: _date_str(value) for key, value in enrichment_latest.items()},
        "target_trade_date": _date_str(target),
    }
    if target is None:
        return {**base, "should_queue": False, "reason": "no_open_trade_date"}
    if target >= current.date() and current.hour < int(min_ready_hour):
        return {**base, "should_queue": False, "reason": "before_evening_data_window"}

    missing = [key for key in enrichments if enrichment_latest.get(key) is None or enrichment_latest[key] < target]
    if not missing:
        return {**base, "should_queue": False, "reason": "already_synced"}

    known_latest = [enrichment_latest[key] for key in missing if enrichment_latest.get(key) is not None]
    start = (min(known_latest) + timedelta(days=1)) if known_latest else target
    # 修复车 DC-11:days_back_limit 接参真限窗——原形参声明后全函数体零使用(jobs.py 配 10 被
    # 静默吞),enrichment 缺口大时回补窗口无上限;起点不早于 target - limit(超窗历史缺口
    # 走 catchup 计划兜底·本 job 只做近窗保鲜)
    limit_floor = target - timedelta(days=max(int(days_back_limit), 1))
    window_capped = start < limit_floor
    if window_capped:
        start = limit_floor
    missing_trade_dates = _open_trade_dates(start, target)
    days_back = max(1, _days_back_for_range(start, target))
    payload = {
        "days_back": days_back,
        "datasets": missing,
        "end_date": target.isoformat(),
    }
    return {
        **base,
        "should_queue": True,
        "reason": "local_enrichment_lag",
        "missing_datasets": missing,
        "missing_trade_dates": [_date_str(item) for item in missing_trade_dates],
        "window_capped": window_capped,  # DC-11:回补窗被 limit 截断(观测·超窗缺口归 catchup)
        "payload": payload,
        "idempotency_suffix": f"{target.isoformat()}:{','.join(missing)}:{days_back}",
    }


def latest_dataset_dates(datasets: Iterable[str]) -> dict[str, date | None]:
    ds_list = list(datasets)
    result: dict[str, date | None] = {dataset: None for dataset in ds_list}
    selects: list[str] = []
    params: dict[str, Any] = {}
    for dataset in ds_list:
        table = DATASET_TABLE.get(dataset)
        if not table:
            continue
        table = require_table(table, allowed=DATASET_TABLE.values())
        param = f"dataset_{len(selects)}"
        params[param] = dataset
        selects.append(f"SELECT :{param} AS dataset, MAX(trade_date) AS latest_date FROM {table}")
    if not selects:
        return result
    rows = fetch_all(" UNION ALL ".join(selects), params)
    for row in rows:
        value = row.get("latest_date")
        result[str(row["dataset"])] = value if isinstance(value, date) else None
    return result


def _today_trade_date(today: date, *, exchange: str) -> date | None:
    row = _calendar_row(today, exchange=exchange)
    if row is None:
        start = today - timedelta(days=10)
        try:
            sync_trade_calendar(start, today, exchange=exchange)
        except Exception:  # noqa: BLE001
            return today if today.weekday() < 5 else None
        row = _calendar_row(today, exchange=exchange)
    if row and int(row.get("is_open") or 0) == 1:
        return today
    return None


def _latest_closed_trade_date(today: date, *, exchange: str = "SSE", lag_days: int = 1) -> date | None:
    target_day = today - timedelta(days=max(int(lag_days), 0))
    row = fetch_one(
        """
        SELECT MAX(cal_date) AS cal_date
        FROM trade_calendar
        WHERE exchange = :exchange
          AND cal_date <= :target_day
          AND COALESCE(is_open, 0) = 1
        """,
        {"exchange": exchange, "target_day": target_day},
    )
    value = row.get("cal_date") if row else None
    if isinstance(value, date):
        return value
    start = target_day - timedelta(days=10)
    try:
        sync_trade_calendar(start, target_day, exchange=exchange)
    except Exception:  # noqa: BLE001
        return _weekday_on_or_before(target_day)
    row = fetch_one(
        """
        SELECT MAX(cal_date) AS cal_date
        FROM trade_calendar
        WHERE exchange = :exchange
          AND cal_date <= :target_day
          AND COALESCE(is_open, 0) = 1
        """,
        {"exchange": exchange, "target_day": target_day},
    )
    value = row.get("cal_date") if row else None
    return value if isinstance(value, date) else _weekday_on_or_before(target_day)


def _open_trade_dates(start: date, end: date, *, exchange: str = "SSE") -> list[date]:
    if start > end:
        return []
    rows = fetch_all(
        """
        SELECT cal_date
        FROM trade_calendar
        WHERE exchange = :exchange
          AND cal_date BETWEEN :start AND :end
          AND COALESCE(is_open, 0) = 1
        ORDER BY cal_date
        """,
        {"exchange": exchange, "start": start, "end": end},
    )
    values = [row.get("cal_date") for row in rows]
    dates = [value for value in values if isinstance(value, date)]
    if dates:
        return dates
    return [start + timedelta(days=offset) for offset in range((end - start).days + 1) if (start + timedelta(days=offset)).weekday() < 5]


def _days_back_for_range(start: date, end: date) -> int:
    return max(1, (end - start).days + 2)


def _weekday_on_or_before(day: date) -> date | None:
    cursor = day
    for _ in range(10):
        if cursor.weekday() < 5:
            return cursor
        cursor -= timedelta(days=1)
    return None


def _calendar_row(day: date, *, exchange: str) -> dict[str, Any] | None:
    return fetch_one(
        """
        SELECT cal_date, is_open
        FROM trade_calendar
        WHERE exchange = :exchange AND cal_date = :day
        LIMIT 1
        """,
        {"exchange": exchange, "day": day},
    )


def _normalize_datasets(datasets: Iterable[str] | None) -> list[str]:
    if not datasets:
        return list(CORE_MARKET_DATASETS)
    normalized: list[str] = []
    for item in datasets:
        key = str(item).strip()
        if key and key in DATASET_TABLE and key not in normalized:
            normalized.append(key)
    return normalized or list(CORE_MARKET_DATASETS)


def _normalize_enrichment_datasets(datasets: Iterable[str] | None) -> list[str]:
    allowed = set(POSTMARKET_ENRICHMENT_DATASETS)
    if not datasets:
        return list(POSTMARKET_ENRICHMENT_DATASETS)
    normalized: list[str] = []
    for item in datasets:
        key = str(item).strip()
        if key in allowed and key in DATASET_TABLE and key not in normalized:
            normalized.append(key)
    return normalized or list(POSTMARKET_ENRICHMENT_DATASETS)


def _date_str(value: date | None) -> str | None:
    return value.isoformat() if isinstance(value, date) else None
