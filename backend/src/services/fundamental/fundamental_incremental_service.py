from __future__ import annotations

import logging
import hashlib
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Callable

from sqlalchemy import text

from src.infrastructure.postgres import fetch_all, fetch_val, session_scope
from src.infrastructure.sql_identifiers import require_table
from src.infrastructure.tushare_client import TushareClient
from src.repositories import risk_model_repository
from src.repositories.fundamental_store import FundamentalStore
from src.services.data_sync.data_freshness import latest_open_trade_date
from src.services.ops import config_service
from src.services.account import account_workspace_service
from src.services.data_sync.data_sync_unit_service import (
    claim_sync_units,
    mark_unit_failed,
    mark_unit_ok,
    prepare_sync_units,
    reclaim_stale_units,
    unit_status_counts,
)
from src.services.data_sync.unit_runner import run_parallel_pool
from src.services.data_sync.unit_runner import run_unit_claim_loop
from src.services.fundamental.fundamental_service import sync_balance_sheet, sync_cashflow, sync_income
from src.services.market.market_data_service import sync_financial_indicator
from src.services.ops.watchlist_service import list_watchlist_ts_codes

logger = logging.getLogger(__name__)

_FUNDAMENTAL_STORE = FundamentalStore()
_FUNDAMENTAL_TABLES = (
    "financial_indicators",
    "income_statements",
    "balance_sheets",
    "cashflow_statements",
)
_FUNDAMENTAL_SYNC_FUNCTIONS = {
    "financial_indicators": sync_financial_indicator,
    "income_statements": sync_income,
    "balance_sheets": sync_balance_sheet,
    "cashflow_statements": sync_cashflow,
}
_VIP_DATASETS = _FUNDAMENTAL_TABLES
_A_SHARE_CODE_RE = re.compile(r"^\d{6}\.(?:SH|SZ|BJ)$")


def _normalize_ts_codes(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw = value.split(",")
    else:
        raw = value
    seen: set[str] = set()
    codes: list[str] = []
    for item in raw:
        code = str(item or "").strip().upper()
        if code and _A_SHARE_CODE_RE.match(code) and code not in seen:
            seen.add(code)
            codes.append(code)
    return codes


def _table_exists(table: str) -> bool:
    try:
        return bool(fetch_val("SELECT to_regclass(:table_name)", {"table_name": f"public.{table}"}))
    except Exception as exc:  # noqa: BLE001
        logger.debug("table existence check failed table=%s err=%s", table, exc)
        return False


def _to_decimal(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


def _to_date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if value in (None, ""):
        return None
    text = str(value)
    for fmt in ("%Y%m%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


# 修复车 RC-1:选码失败不再只留 debug 痕——warning + 失败收进 failures 通道随结果上报,
# 「单源 DB 抖动静默缩小同步范围 / 全源失败 0 码报成功」两种静默态均可见
def _record_selector_failure(failures: dict[str, str] | None, source: str, exc: Exception) -> None:
    logger.warning("fundamental target selector failed source=%s err=%s", source, exc)
    if failures is not None:
        failures[source] = str(exc)[:200]


def _query_codes(
    sql: str,
    params: dict[str, Any] | None = None,
    *,
    source: str = "query",
    failures: dict[str, str] | None = None,
) -> list[str]:
    try:
        rows = [next(iter(row.values())) for row in fetch_all(sql, params or {})]
        return _normalize_ts_codes(rows)
    except Exception as exc:  # noqa: BLE001
        _record_selector_failure(failures, source, exc)
        return []


def _account_position_codes(
    *, user_id: int | None, account_id: int | None, limit: int, failures: dict[str, str] | None = None
) -> list[str]:
    if user_id is not None:
        try:
            return _normalize_ts_codes(account_workspace_service.list_position_ts_codes(int(user_id), account_id))
        except Exception as exc:  # noqa: BLE001
            _record_selector_failure(failures, "positions", exc)
            return []
    if not _table_exists("account_positions"):
        return []
    account_filter = "AND account_id = :account_id" if account_id is not None else ""
    return _query_codes(
        # tenant-ok: system sync fallback only reads DISTINCT ts_code, not user rows.
        f"""
        SELECT DISTINCT ts_code
        FROM account_positions
        WHERE ts_code IS NOT NULL
          AND COALESCE(status, 'ACTIVE') = 'ACTIVE'
          {account_filter}
        ORDER BY ts_code
        LIMIT :limit
        """,
        {"limit": int(limit), "account_id": account_id},
        source="positions",
        failures=failures,
    )


def _watchlist_codes(
    *, user_id: int | None, account_id: int | None, limit: int, failures: dict[str, str] | None = None
) -> list[str]:
    if user_id is not None:
        try:
            return _normalize_ts_codes(list_watchlist_ts_codes(user_id=int(user_id), account_id=account_id))
        except Exception as exc:  # noqa: BLE001
            _record_selector_failure(failures, "watchlist", exc)
            return []
    if not _table_exists("watchlist"):
        return []
    account_filter = "AND account_id = :account_id" if account_id is not None else ""
    return _query_codes(
        # tenant-ok: system sync fallback only reads DISTINCT ts_code, not user rows.
        f"""
        SELECT DISTINCT ts_code
        FROM watchlist
        WHERE ts_code IS NOT NULL
          AND COALESCE(status, 'ACTIVE') = 'ACTIVE'
          {account_filter}
        ORDER BY ts_code
        LIMIT :limit
        """,
        {"limit": int(limit), "account_id": account_id},
        source="watchlist",
        failures=failures,
    )


def _recent_event_codes(limit: int, failures: dict[str, str] | None = None) -> list[str]:
    if not _table_exists("event_stock_impacts"):
        return []
    rows = _query_codes(
        """
        SELECT DISTINCT ts_code
        FROM event_stock_impacts
        WHERE ts_code IS NOT NULL
        ORDER BY ts_code
        LIMIT :limit
        """,
        {"limit": int(limit)},
        source="recent_events",
        failures=failures,
    )
    return rows


def _stock_metadata_codes(limit: int, failures: dict[str, str] | None = None) -> list[str]:
    if not _table_exists("stock_metadata"):
        return []
    return _query_codes(
        """
        SELECT m.ts_code
        FROM stock_metadata m
        WHERE COALESCE(m.status, 'L') = 'L'
          AND m.ts_code ~ '^[0-9]{6}\\.(SH|SZ|BJ)$'
        ORDER BY m.ts_code
        LIMIT :limit
        """,
        {"limit": int(limit)},
        source="stock_metadata",
        failures=failures,
    )


def _latest_fundamental_dates(ts_code: str) -> dict[str, str | None]:
    result: dict[str, str | None] = {table: None for table in _FUNDAMENTAL_TABLES}
    code = str(ts_code).upper()
    with session_scope() as session:
        for table in _FUNDAMENTAL_TABLES:
            table_name = require_table(table, allowed=_FUNDAMENTAL_TABLES)
            try:
                latest = session.execute(
                    text(f"SELECT MAX(end_date) FROM {table_name} WHERE ts_code = :ts_code"),
                    {"ts_code": code},
                ).scalar_one_or_none()
            except Exception as exc:  # noqa: BLE001
                logger.debug("latest fundamental date failed table=%s ts_code=%s err=%s", table, ts_code, exc)
                latest = None
            result[table] = latest.isoformat() if isinstance(latest, date) else None
    return result


def _latest_fundamental_dates_for_codes(codes: list[str]) -> dict[str, dict[str, str | None]]:
    normalized = _normalize_ts_codes(codes)
    latest_by_code: dict[str, dict[str, str | None]] = {
        code: {table: None for table in _FUNDAMENTAL_TABLES}
        for code in normalized
    }
    if not normalized:
        return latest_by_code
    for table in _FUNDAMENTAL_TABLES:
        try:
            rows = fetch_all(
                f"""
                SELECT ts_code, MAX(end_date) AS latest_date
                FROM {table}
                WHERE ts_code = ANY(:codes)
                GROUP BY ts_code
                """,
                {"codes": normalized},
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("bulk latest fundamental date failed table=%s err=%s", table, exc)
            continue
        for row in rows:
            code = str(row.get("ts_code") or "").upper()
            value = row.get("latest_date")
            if code in latest_by_code and isinstance(value, date):
                latest_by_code[code][table] = value.isoformat()
    return latest_by_code


def _stale_tables(latest_dates: dict[str, str | None], *, cutoff: date) -> list[str]:
    stale: list[str] = []
    for table in _FUNDAMENTAL_TABLES:
        value = latest_dates.get(table)
        if not value:
            stale.append(table)
            continue
        try:
            if date.fromisoformat(value) < cutoff:
                stale.append(table)
        except ValueError:
            stale.append(table)
    return stale


def list_fundamental_incremental_targets(
    *,
    ts_codes: Any = None,
    user_id: int | None = None,
    account_id: int | None = None,
    max_symbols: int = 300,
    stale_days: int = 220,
    force: bool = False,
) -> dict[str, Any]:
    limit = max(int(max_symbols), 1)
    explicit = _normalize_ts_codes(ts_codes)
    selector_failures: dict[str, str] = {}  # RC-1:选码失败通道(source → 错误摘要)
    sources = {
        "explicit": explicit,
        "positions": _account_position_codes(user_id=user_id, account_id=account_id, limit=limit, failures=selector_failures),
        "watchlist": _watchlist_codes(user_id=user_id, account_id=account_id, limit=limit, failures=selector_failures),
        "stock_metadata": _stock_metadata_codes(limit, failures=selector_failures),
        "recent_events": _recent_event_codes(limit, failures=selector_failures),
    }
    seen: set[str] = set()
    candidates: list[tuple[str, str]] = []
    for source, codes in sources.items():
        for code in codes:
            if code in seen:
                continue
            seen.add(code)
            candidates.append((source, code))
            if len(candidates) >= limit:
                break
        if len(candidates) >= limit:
            break
    latest_by_code = {} if force else _latest_fundamental_dates_for_codes([code for _, code in candidates])
    ordered: list[dict[str, Any]] = []
    for source, code in candidates:
        latest_dates = {} if force else latest_by_code.get(code, {table: None for table in _FUNDAMENTAL_TABLES})
        stale = (
            _FUNDAMENTAL_TABLES
            if force
            else tuple(_stale_tables(latest_dates, cutoff=date.today() - timedelta(days=max(int(stale_days), 1))))
        )
        if force or stale or source == "explicit":
            ordered.append(
                {
                    "ts_code": code,
                    "source": source,
                    "latest_dates": latest_dates,
                    "stale_tables": list(stale),
                }
            )
    return {
        "target_count": len(ordered),
        "max_symbols": limit,
        "stale_days": int(stale_days),
        "force": force,
        "source_counts": {key: len(value) for key, value in sources.items()},
        "selector_failures": selector_failures,  # RC-1:非空=有源选码失败,0 码≠无目标
        "targets": ordered,
    }


def _enabled_fundamental_tables(
    *,
    include_financial_indicator: bool,
    include_income: bool,
    include_balance: bool,
    include_cashflow: bool,
) -> list[str]:
    enabled: list[str] = []
    if include_financial_indicator:
        enabled.append("financial_indicators")
    if include_income:
        enabled.append("income_statements")
    if include_balance:
        enabled.append("balance_sheets")
    if include_cashflow:
        enabled.append("cashflow_statements")
    return enabled


def _fundamental_group_key(
    *,
    start: date,
    end: date,
    units: list[dict[str, Any]],
    stale_days: int,
    lookback_days: int,
    force: bool,
    user_id: int | None,
    account_id: int | None,
) -> str:
    parts = [
        start.isoformat(),
        end.isoformat(),
        str(int(stale_days)),
        str(int(lookback_days)),
        str(bool(force)),
        str(user_id or ""),
        str(account_id or ""),
    ]
    parts.extend(
        f"{unit['dataset']}:{unit['entity_id']}:{unit['window_start']}:{unit['window_end']}"
        for unit in sorted(units, key=lambda item: (str(item["dataset"]), str(item["entity_id"])))
    )
    digest = hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:16]
    return f"fundamental-incremental:{start.isoformat()}:{end.isoformat()}:{digest}"


def _fundamental_unit_plan(
    *,
    targets: list[dict[str, Any]],
    start: date,
    end: date,
    enabled_tables: list[str],
    force: bool,
    stale_days: int,
    lookback_days: int,
    user_id: int | None,
    account_id: int | None,
) -> tuple[str, list[dict[str, Any]]]:
    raw_units: list[dict[str, Any]] = []
    for target in targets:
        code = str(target.get("ts_code") or "").strip().upper()
        if not code:
            continue
        stale_tables = set(_FUNDAMENTAL_TABLES if force else (target.get("stale_tables") or []))
        for table in enabled_tables:
            if table not in _FUNDAMENTAL_SYNC_FUNCTIONS:
                continue
            if not force and table not in stale_tables:
                continue
            raw_units.append(
                {
                    "dataset": table,
                    "provider": "tushare",
                    "entity_type": "stock",
                    "entity_id": code,
                    "window_start": start,
                    "window_end": end,
                    "max_attempts": 3,
                    "metadata": {
                        "source": target.get("source"),
                        "latest_dates": target.get("latest_dates") or {},
                        "stale_tables": sorted(stale_tables),
                        "stale_days": int(stale_days),
                        "lookback_days": int(lookback_days),
                        "user_id": user_id,
                        "account_id": account_id,
                    },
                }
            )

    group_key = _fundamental_group_key(
        start=start,
        end=end,
        units=raw_units,
        stale_days=stale_days,
        lookback_days=lookback_days,
        force=force,
        user_id=user_id,
        account_id=account_id,
    )
    for unit in raw_units:
        unit["idempotency_key"] = (
            f"{group_key}:{unit['dataset']}:{unit['entity_id']}:{unit['window_start']}:{unit['window_end']}"
        )
    return group_key, raw_units


def _coerce_date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if value in (None, ""):
        return None
    return date.fromisoformat(str(value)[:10])


def _date_span(start: date, end: date) -> list[date]:
    if start > end:
        raise ValueError("start date must be <= end date")
    try:
        dates = risk_model_repository.open_trade_dates(start_date=start, end_date=end)
    except Exception as exc:  # noqa: BLE001 - trade calendar may be absent in fresh dev DBs
        logger.debug("open trade dates unavailable for fundamental vip span, fallback to calendar days: %s", exc)
        dates = []
    if dates:
        return dates
    days = (end - start).days
    return [start + timedelta(days=index) for index in range(days + 1)]


def _vip_dataset_flags(
    *,
    include_financial_indicator: bool,
    include_income: bool,
    include_balance: bool,
    include_cashflow: bool,
) -> list[str]:
    datasets: list[str] = []
    if include_financial_indicator:
        datasets.append("financial_indicators")
    if include_income:
        datasets.append("income_statements")
    if include_balance:
        datasets.append("balance_sheets")
    if include_cashflow:
        datasets.append("cashflow_statements")
    return datasets


def _dedupe_vintage_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep every vintage and drop only byte-identical storage keys."""

    chosen: dict[tuple[str, date, date, str], dict[str, Any]] = {}
    for row in rows:
        code = str(row.get("ts_code") or "").strip().upper()
        end = _to_date(row.get("end_date"))
        ann = _to_date(row.get("ann_date"))
        if not code or end is None or ann is None:
            continue
        normalized = {
            **row,
            "ts_code": code,
            "end_date": end,
            "ann_date": ann,
            "report_type": str(row.get("report_type") or ""),
            "update_flag": str(row.get("update_flag") or ""),
        }
        key = (code, end, ann, normalized["report_type"])
        current = chosen.get(key)
        if current is None or _row_preference(normalized) > _row_preference(current):
            chosen[key] = normalized
    return list(chosen.values())


def _row_preference(row: dict[str, Any]) -> tuple[int, date, str]:
    update_flag = 1 if str(row.get("update_flag") or "") == "1" else 0
    ann = _to_date(row.get("ann_date")) or date.min
    report_type = str(row.get("report_type") or "")
    return update_flag, ann, report_type


def _vip_payload(dataset: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = _dedupe_vintage_rows(rows)
    if dataset == "financial_indicators":
        return [
            {
                "ts_code": row.get("ts_code"),
                "end_date": row.get("end_date"),
                "ann_date": row.get("ann_date"),
                "report_type": row.get("report_type"),
                "update_flag": row.get("update_flag"),
                "roe": _to_decimal(row.get("roe")),
                "grossprofit_margin": _to_decimal(row.get("grossprofit_margin")),
                "netprofit_margin": _to_decimal(row.get("netprofit_margin")),
                "debt_to_assets": _to_decimal(row.get("debt_to_assets")),
                "current_ratio": _to_decimal(row.get("current_ratio")),
                "quick_ratio": _to_decimal(row.get("quick_ratio")),
                "eps": _to_decimal(row.get("eps")),
                "bps": _to_decimal(row.get("bps")),
                "ocfps": _to_decimal(row.get("ocfps")),
            }
            for row in rows
        ]
    if dataset == "income_statements":
        return [
            {
                "ts_code": row.get("ts_code"),
                "end_date": row.get("end_date"),
                "ann_date": row.get("ann_date"),
                "report_type": row.get("report_type"),
                "update_flag": row.get("update_flag"),
                "total_revenue": _to_decimal(row.get("total_revenue")),
                "revenue": _to_decimal(row.get("revenue")),
                "oper_cost": _to_decimal(row.get("oper_cost")),
                "operate_profit": _to_decimal(row.get("operate_profit")),
                "total_profit": _to_decimal(row.get("total_profit")),
                "n_income": _to_decimal(row.get("n_income")),
                "n_income_attr_p": _to_decimal(row.get("n_income_attr_p")),
                "sell_exp": _to_decimal(row.get("sell_exp")),
                "admin_exp": _to_decimal(row.get("admin_exp")),
            }
            for row in rows
        ]
    if dataset == "balance_sheets":
        return [
            {
                "ts_code": row.get("ts_code"),
                "end_date": row.get("end_date"),
                "ann_date": row.get("ann_date"),
                "report_type": row.get("report_type"),
                "update_flag": row.get("update_flag"),
                "total_assets": _to_decimal(row.get("total_assets")),
                "total_liab": _to_decimal(row.get("total_liab")),
                "total_hldr_eqy_inc_min_int": _to_decimal(row.get("total_hldr_eqy_inc_min_int")),
                "money_cap": _to_decimal(row.get("money_cap")),
                "accounts_receiv": _to_decimal(row.get("accounts_receiv")),
                "inventories": _to_decimal(row.get("inventories")),
                "total_cur_assets": _to_decimal(row.get("total_cur_assets")),
                "total_cur_liab": _to_decimal(row.get("total_cur_liab")),
                "undistr_porfit": _to_decimal(row.get("undistr_porfit")),
                "surplus_rese": _to_decimal(row.get("surplus_rese")),
                "fix_assets": _to_decimal(row.get("fix_assets")),
            }
            for row in rows
        ]
    if dataset == "cashflow_statements":
        return [
            {
                "ts_code": row.get("ts_code"),
                "end_date": row.get("end_date"),
                "ann_date": row.get("ann_date"),
                "report_type": row.get("report_type"),
                "update_flag": row.get("update_flag"),
                "n_cashflow_act": _to_decimal(row.get("n_cashflow_act")),
                "n_cashflow_inv_act": _to_decimal(row.get("n_cashflow_inv_act")),
                "n_cash_flows_fnc_act": _to_decimal(row.get("n_cash_flows_fnc_act")),
                "c_fr_sale_sg": _to_decimal(row.get("c_fr_sale_sg")),
                "free_cashflow": _to_decimal(row.get("free_cashflow")),
                "depr_fa_coga_dpba": _to_decimal(row.get("depr_fa_coga_dpba")),
            }
            for row in rows
        ]
    raise ValueError(f"unsupported vip dataset: {dataset}")


def _fetch_vip_rows(client: TushareClient, dataset: str, ann_date: date) -> list[dict[str, Any]]:
    if dataset == "financial_indicators":
        return client.financial_indicator_vip_by_ann_date(ann_date)
    if dataset == "income_statements":
        return client.income_vip_by_ann_date(ann_date)
    if dataset == "balance_sheets":
        return client.balance_sheet_vip_by_ann_date(ann_date)
    if dataset == "cashflow_statements":
        return client.cashflow_vip_by_ann_date(ann_date)
    raise ValueError(f"unsupported vip dataset: {dataset}")


def _fetch_vip_rows_by_period(client: TushareClient, dataset: str, period: date) -> list[dict[str, Any]]:
    if dataset == "financial_indicators":
        return client.financial_indicator_vip_by_period(period)
    if dataset == "income_statements":
        return client.income_vip_by_period(period)
    if dataset == "balance_sheets":
        return client.balance_sheet_vip_by_period(period)
    if dataset == "cashflow_statements":
        return client.cashflow_vip_by_period(period)
    raise ValueError(f"unsupported vip dataset: {dataset}")


def _write_vip_payload(dataset: str, payload: list[dict[str, Any]]) -> int:
    if dataset == "financial_indicators":
        return _FUNDAMENTAL_STORE.upsert_financial_indicators(payload)
    if dataset == "income_statements":
        return _FUNDAMENTAL_STORE.upsert_income_statements(payload)
    if dataset == "balance_sheets":
        return _FUNDAMENTAL_STORE.upsert_balance_sheets(payload)
    if dataset == "cashflow_statements":
        return _FUNDAMENTAL_STORE.upsert_cashflow_statements(payload)
    raise ValueError(f"unsupported vip dataset: {dataset}")


def sync_fundamental_vip_dataset_by_ann_date(
    *,
    dataset: str,
    ann_date: date,
    client: TushareClient | None = None,
) -> dict[str, Any]:
    if dataset not in _VIP_DATASETS:
        raise ValueError(f"unsupported vip dataset: {dataset}")
    api = client or config_service.make_system_tushare_client(timeout=90)
    rows = _fetch_vip_rows(api, dataset, ann_date)
    payload = _vip_payload(dataset, rows)
    written = _write_vip_payload(dataset, payload)
    return {
        "dataset": dataset,
        "ann_date": ann_date.isoformat(),
        "source": f"tushare.{_vip_api_name(dataset)}",
        "rows_fetched": len(rows),
        "rows_after_vintage_key_dedupe": len(payload),
        "rows_written": int(written or 0),
        "store_key": "(ts_code,end_date,ann_date,report_type)",
        "vintage_note": "VIP vintage rows are retained; current/latest preference is applied only by read paths.",
    }


def sync_fundamental_vip_dataset_by_period(
    *,
    dataset: str,
    period: date,
    client: TushareClient | None = None,
) -> dict[str, Any]:
    if dataset not in _VIP_DATASETS:
        raise ValueError(f"unsupported vip dataset: {dataset}")
    api = client or config_service.make_system_tushare_client(timeout=90)
    rows = _fetch_vip_rows_by_period(api, dataset, period)
    payload = _vip_payload(dataset, rows)
    written = _write_vip_payload(dataset, payload)
    return {
        "dataset": dataset,
        "period": period.isoformat(),
        "source": f"tushare.{_vip_api_name(dataset)}",
        "rows_fetched": len(rows),
        "rows_after_vintage_key_dedupe": len(payload),
        "rows_written": int(written or 0),
        "store_key": "(ts_code,end_date,ann_date,report_type)",
        "vintage_note": "VIP period backfill preserves every available Tushare vintage; old missing vintages remain a source limitation.",
    }


def _vip_api_name(dataset: str) -> str:
    return {
        "financial_indicators": "fina_indicator_vip",
        "income_statements": "income_vip",
        "balance_sheets": "balancesheet_vip",
        "cashflow_statements": "cashflow_vip",
    }[dataset]


def _vip_group_key(*, ann_dates: list[date], datasets: list[str]) -> str:
    digest = hashlib.sha1(
        "|".join(
            [
                ",".join(day.isoformat() for day in ann_dates),
                ",".join(datasets),
                "vip-ann-date-v2-vintage-key",
            ]
        ).encode("utf-8")
    ).hexdigest()[:16]
    start = ann_dates[0].isoformat() if ann_dates else "none"
    end = ann_dates[-1].isoformat() if ann_dates else "none"
    return f"fundamental-vip-ann-date:{start}:{end}:{digest}"


def _vip_period_group_key(*, periods: list[date], datasets: list[str]) -> str:
    digest = hashlib.sha1(
        "|".join(
            [
                ",".join(day.isoformat() for day in periods),
                ",".join(datasets),
                "vip-period-vintage-v2-fund-score-columns",
            ]
        ).encode("utf-8")
    ).hexdigest()[:16]
    start = periods[0].isoformat() if periods else "none"
    end = periods[-1].isoformat() if periods else "none"
    return f"fundamental-vip-period-vintage:{start}:{end}:{digest}"


def _vip_units(*, group_key: str, ann_dates: list[date], datasets: list[str]) -> list[dict[str, Any]]:
    units: list[dict[str, Any]] = []
    for ann in ann_dates:
        for dataset in datasets:
            units.append(
                {
                    "dataset": dataset,
                    "provider": "tushare_vip",
                    "entity_type": "ann_date",
                    "entity_id": ann.isoformat(),
                    "window_start": ann,
                    "window_end": ann,
                    "max_attempts": 3,
                    "idempotency_key": f"{group_key}:{ann.isoformat()}:{dataset}",
                    "metadata": {
                        "ann_date": ann.isoformat(),
                        "api_name": _vip_api_name(dataset),
                        "sync_mode": "vip_ann_date",
                    },
                }
            )
    return units


def _vip_period_units(*, group_key: str, periods: list[date], datasets: list[str]) -> list[dict[str, Any]]:
    units: list[dict[str, Any]] = []
    for period in periods:
        for dataset in datasets:
            units.append(
                {
                    "dataset": dataset,
                    "provider": "tushare_vip",
                    "entity_type": "period",
                    "entity_id": period.isoformat(),
                    "window_start": period,
                    "window_end": period,
                    "max_attempts": 3,
                    "idempotency_key": f"{group_key}:{period.isoformat()}:{dataset}",
                    "metadata": {
                        "period": period.isoformat(),
                        "api_name": _vip_api_name(dataset),
                        "sync_mode": "vip_period_vintage",
                    },
                }
            )
    return units


def run_fundamental_vip_ann_date_sync(
    *,
    ann_date: date | str | None = None,
    start_ann_date: date | str | None = None,
    end_ann_date: date | str | None = None,
    include_financial_indicator: bool = True,
    include_income: bool = True,
    include_balance: bool = True,
    include_cashflow: bool = True,
    workers: int | None = None,
    task_run_id: int | None = None,
    progress_callback: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    if not config_service.is_system_tushare_configured():
        return {"skipped": True, "reason": "Tushare missing", "sync_mode": "vip_ann_date"}
    target = _coerce_date(ann_date)
    start = _coerce_date(start_ann_date) or target
    end = _coerce_date(end_ann_date) or target
    if start is None or end is None:
        latest = latest_open_trade_date(date.today())
        if latest is None:
            raise ValueError("ann_date is required when trade_calendar has no latest open date")
        start = end = latest
    ann_dates = _date_span(start, end)
    datasets = _vip_dataset_flags(
        include_financial_indicator=include_financial_indicator,
        include_income=include_income,
        include_balance=include_balance,
        include_cashflow=include_cashflow,
    )
    group_key = _vip_group_key(ann_dates=ann_dates, datasets=datasets)
    unit_plan = _vip_units(group_key=group_key, ann_dates=ann_dates, datasets=datasets)
    prepared = prepare_sync_units(group_key=group_key, units=unit_plan, task_run_id=task_run_id)
    reclaimed = reclaim_stale_units(group_key=group_key, stale_minutes=60)
    initial_counts = unit_status_counts(group_key)
    total_units = sum(initial_counts.values()) or len(unit_plan)
    if progress_callback:
        done_units = initial_counts.get("OK", 0) + initial_counts.get("SKIPPED", 0)
        progress_callback(done_units, total_units, "fundamental vip units prepared")

    worker_count = max(1, min(int(workers), 4)) if workers is not None else min(config_service.get_system_tushare_parallel_workers(), 4)
    results: list[dict[str, Any]] = []
    cancelled = False

    def run_one(unit: dict[str, Any]) -> dict[str, Any]:
        unit_id = int(unit["id"])
        dataset = str(unit.get("dataset") or "")
        unit_ann = _coerce_date(unit.get("window_start")) or start
        try:
            result = sync_fundamental_vip_dataset_by_ann_date(dataset=dataset, ann_date=unit_ann)
            entry = {"unit_id": unit_id, "ok": True, **result}
            mark_unit_ok(
                unit_id,
                rows_fetched=int(result.get("rows_fetched") or 0),
                rows_written=int(result.get("rows_written") or 0),
                metadata={"result": entry},
            )
        except Exception as exc:  # noqa: BLE001
            entry = {
                "unit_id": unit_id,
                "dataset": dataset,
                "ann_date": unit_ann.isoformat(),
                "ok": False,
                "error": str(exc)[:300],
            }
            mark_unit_failed(
                unit_id,
                error_code=type(exc).__name__,
                error_summary=str(exc)[:1000],
                metadata={"result": entry},
            )
        return entry

    while True:
        if cancel_check and cancel_check():
            cancelled = True
            break
        claimed = claim_sync_units(group_key=group_key, limit=max(worker_count, 1), task_run_id=task_run_id)
        if not claimed:
            break
        # 最后清理车(2026-07-09):CONSOLIDATE copy-paste 池遗留 → 并入 run_parallel_pool
        # (≤1 串行/池收集同构·run_one 自吞异常 mark_unit_failed·completion 序保持原 append 语义)
        batch_results = run_parallel_pool(
            claimed, run_one, worker_count=worker_count,
            progress_stage="fundamental-vip", result_order="completion",
        )
        results.extend(batch_results)
        if progress_callback:
            counts = unit_status_counts(group_key)
            progress_callback(
                counts.get("OK", 0) + counts.get("FAILED", 0) + counts.get("SKIPPED", 0),
                sum(counts.values()) or total_units,
                "fundamental vip units running",
            )

    final_counts = unit_status_counts(group_key)
    return {
        "sync_mode": "vip_ann_date",
        "group_key": group_key,
        "ann_dates": [day.isoformat() for day in ann_dates],
        "dataset_count": len(datasets),
        "datasets": datasets,
        "planned_units": len(unit_plan),
        "prepared": prepared,
        "reclaimed_stale_units": reclaimed,
        "unit_status_counts": final_counts,
        "ok_count": final_counts.get("OK", 0),
        "failed_count": final_counts.get("FAILED", 0),
        "cancelled": bool(cancelled or final_counts.get("PENDING", 0) or final_counts.get("RUNNING", 0)),
        "call_count_model": "4 Tushare VIP calls per ann_date when all core datasets enabled",
        "rows_fetched": sum(int(item.get("rows_fetched") or 0) for item in results),
        "rows_written": sum(int(item.get("rows_written") or 0) for item in results),
        "sample": results[:20],
        "failed": [item for item in results if not item.get("ok")][:50],
        "fallback": "legacy per-ts_code run_fundamental_incremental_sync remains available for targeted repair or VIP outage fallback",
    }


def _quarter_ends(start: date, end: date) -> list[date]:
    quarter_ends: list[date] = []
    for year in range(start.year, end.year + 1):
        for month, day in ((3, 31), (6, 30), (9, 30), (12, 31)):
            current = date(year, month, day)
            if start <= current <= end:
                quarter_ends.append(current)
    return quarter_ends


def fundamental_disclosure_coverage_for_period(
    *,
    end_date: date | str,
    as_of_date: date | str | None = None,
    client: TushareClient | None = None,
) -> dict[str, Any]:
    period = _coerce_date(end_date)
    if period is None:
        raise ValueError("end_date is required")
    as_of = _coerce_date(as_of_date) or date.today()
    api = client or config_service.make_system_tushare_client(timeout=90)
    disclosure_rows = api.disclosure_date_by_period(period)
    expected_codes = sorted(
        {
            str(row.get("ts_code") or "").strip().upper()
            for row in disclosure_rows
            if _A_SHARE_CODE_RE.match(str(row.get("ts_code") or "").strip().upper())
        }
    )
    expected_count = len(expected_codes)
    tables: dict[str, dict[str, Any]] = {}
    for table in _FUNDAMENTAL_TABLES:
        table_name = require_table(table, allowed=_FUNDAMENTAL_TABLES)
        present = 0
        if expected_codes:
            rows = fetch_all(
                f"""
                SELECT COUNT(DISTINCT ts_code) AS count
                FROM {table_name}
                WHERE end_date = :end_date
                  AND ann_date IS NOT NULL
                  AND ann_date <= :as_of_date
                  AND ts_code = ANY(:codes)
                """,
                {"end_date": period, "as_of_date": as_of, "codes": expected_codes},
            )
            present = int((rows[0] or {}).get("count") or 0) if rows else 0
        ratio = (present / expected_count) if expected_count else 0.0
        tables[table] = {
            "expected": expected_count,
            "present": present,
            "coverage_ratio": round(ratio, 6),
        }
    min_ratio = min((item["coverage_ratio"] for item in tables.values()), default=0.0)
    return {
        "end_date": period.isoformat(),
        "as_of_date": as_of.isoformat(),
        "source": "tushare.disclosure_date(end_date)",
        "expected_count": expected_count,
        "expected_sample": expected_codes[:10],
        "tables": tables,
        "min_coverage_ratio": min_ratio,
        "pit": "coverage numerator requires ann_date <= as_of_date; denominator is disclosure_date(end_date)",
    }


def run_fundamental_incremental_sync(
    *,
    ts_codes: Any = None,
    user_id: int | None = None,
    account_id: int | None = None,
    max_symbols: int = 300,
    stale_days: int = 220,
    lookback_days: int = 460,
    force: bool = False,
    include_financial_indicator: bool = True,
    include_income: bool = True,
    include_balance: bool = True,
    include_cashflow: bool = True,
    workers: int | None = None,
    task_run_id: int | None = None,
    progress_callback: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    target_result = list_fundamental_incremental_targets(
        ts_codes=ts_codes,
        user_id=user_id,
        account_id=account_id,
        max_symbols=max_symbols,
        stale_days=stale_days,
        force=force,
    )
    end = date.today()
    start = end - timedelta(days=max(int(lookback_days), 1))
    enabled_tables = _enabled_fundamental_tables(
        include_financial_indicator=include_financial_indicator,
        include_income=include_income,
        include_balance=include_balance,
        include_cashflow=include_cashflow,
    )
    group_key, unit_plan = _fundamental_unit_plan(
        targets=target_result["targets"],
        start=start,
        end=end,
        enabled_tables=enabled_tables,
        force=force,
        stale_days=stale_days,
        lookback_days=lookback_days,
        user_id=user_id,
        account_id=account_id,
    )
    prepared = prepare_sync_units(group_key=group_key, units=unit_plan, task_run_id=task_run_id)
    reclaimed = reclaim_stale_units(group_key=group_key, stale_minutes=60)
    initial_counts = unit_status_counts(group_key)
    total_units = sum(initial_counts.values()) or len(unit_plan)
    if progress_callback:
        done_units = initial_counts.get("OK", 0) + initial_counts.get("SKIPPED", 0)
        progress_callback(done_units, total_units, "fundamental units prepared")
    if not unit_plan:
        return {
            **target_result,
            "group_key": group_key,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "enabled_tables": enabled_tables,
            "planned_units": 0,
            "prepared": prepared,
            "reclaimed_stale_units": reclaimed,
            "unit_status_counts": initial_counts,
            "ok_count": initial_counts.get("OK", 0),
            "failed_count": initial_counts.get("FAILED", 0),
            "results": [],
        }

    worker_count = max(1, min(int(workers), 16)) if workers is not None else config_service.get_system_tushare_parallel_workers()

    def run_one(unit: dict[str, Any]) -> dict[str, Any]:
        unit_id = int(unit["id"])
        table = str(unit.get("dataset") or "")
        code = str(unit.get("entity_id") or "").strip().upper()
        win_start = _coerce_date(unit.get("window_start")) or start
        win_end = _coerce_date(unit.get("window_end")) or end
        try:
            fn = _FUNDAMENTAL_SYNC_FUNCTIONS[table]
            result = fn(ts_code=code, start_date=win_start, end_date=win_end)
            rows_fetched = int(result.get("synced") or 0)
            rows_written = int(result.get("postgres_synced", rows_fetched) or 0)
            entry = {
                "ts_code": code,
                "table": table,
                "start_date": win_start.isoformat(),
                "end_date": win_end.isoformat(),
                "ok": True,
                "synced": rows_fetched,
                "postgres_synced": rows_written,
            }
            mark_unit_ok(unit_id, rows_fetched=rows_fetched, rows_written=rows_written, metadata={"result": entry})
        except Exception as exc:  # noqa: BLE001
            entry = {
                "ts_code": code,
                "table": table,
                "start_date": win_start.isoformat(),
                "end_date": win_end.isoformat(),
                "ok": False,
                "error": str(exc)[:300],
            }
            mark_unit_failed(
                unit_id,
                error_code=type(exc).__name__,
                error_summary=str(exc)[:1000],
                metadata={"result": entry},
            )
        return entry

    # Thin shell over run_unit_claim_loop (CONSOLIDATE-001 P3d-1). Gap-near continuous
    # fill in parallel; the worker_count<=1 serial path (claim limit=1, run inline, emit
    # per iteration) is the loop's serial_when_single mode. reclaim + the prepared emit +
    # the empty-plan early return stay in this shell (above); summary assembly stays here.
    # 性能铁律: worker_count*2 fill ceiling, claim limit (=needed pool / =1 serial), single-pop,
    # the max(worker_count,12) parallel progress throttle + final emit are transcribed verbatim.
    def _emit_running(stage: str) -> None:
        counts = unit_status_counts(group_key)
        processed = counts.get("OK", 0) + counts.get("FAILED", 0) + counts.get("SKIPPED", 0)
        progress_callback(processed, sum(counts.values()), stage)

    outcome = run_unit_claim_loop(
        group_key=group_key,
        run_one=run_one,
        worker_count=worker_count,
        reclaim="none",
        marking="per_unit",
        rounds="until_drained",
        capacity=worker_count * 2,
        cancel_check=cancel_check,
        progress_emit=_emit_running if progress_callback else None,
        progress_running="fundamental units running",
        progress_finished="fundamental units running",
        progress_every=max(worker_count, 12),
        task_run_id=task_run_id,
        thread_name_prefix="tushare-fundamental-units",
        serial_when_single=True,
        serial_claim_limit=1,
    )
    results = outcome.results
    final_counts = outcome.counts
    return {
        **target_result,
        "group_key": group_key,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "enabled_tables": enabled_tables,
        "parallel_workers": worker_count,
        "planned_units": len(unit_plan),
        "prepared": prepared,
        "reclaimed_stale_units": reclaimed,
        "unit_status_counts": final_counts,
        "processed_units": final_counts.get("OK", 0) + final_counts.get("FAILED", 0) + final_counts.get("SKIPPED", 0),
        "ok_count": final_counts.get("OK", 0),
        "failed_count": final_counts.get("FAILED", 0),
        "cancelled": outcome.cancelled or bool(final_counts.get("PENDING", 0) or final_counts.get("RUNNING", 0)),
        "results": results,
        "failed": [item for item in results if not item.get("ok")][:50],
    }
