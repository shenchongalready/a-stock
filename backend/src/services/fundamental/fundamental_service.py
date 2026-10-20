"""阶段4 收尾：FundamentalDataService + 缓存过期判断。

在 stock_basic / daily_quotes / daily_basic / financial_indicators 基础上，
新增 income_statements / balance_sheets / cashflow_statements 三张三大报表表，并提供：
- sync_income / sync_balance_sheet / sync_cashflow（通过 TushareClient）。
- list_income / list_balance_sheet / list_cashflow。
- cache_status：返回每张表对该 ts_code 的最新日期与是否过期。
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from src.infrastructure.tushare_client import TushareClient
from src.repositories.fundamental_store import FundamentalStore
from src.repositories.timescale_store import TimescaleHistoricalStore
from src.services.data_sync.unit_runner import run_parallel_pool
from src.services.ops import config_service


_FUNDAMENTAL_STORE = FundamentalStore()
_TIMESCALE_STORE = TimescaleHistoricalStore()


def _parallel_workers(value: int | None = None) -> int:
    return config_service.get_system_tushare_parallel_workers(value)


def _to_decimal(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


def _to_date(value: Any) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    text = str(value)
    for fmt in ("%Y%m%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def sync_income(ts_code: str, start_date: date | None = None, end_date: date | None = None) -> dict[str, Any]:
    rows = config_service.make_system_tushare_client().get_income(ts_code=ts_code, start_date=start_date, end_date=end_date)
    synced = _FUNDAMENTAL_STORE.upsert_income_statements(
        [
            {
                "ts_code": r.get("ts_code"),
                "end_date": _to_date(r.get("end_date")),
                "ann_date": _to_date(r.get("ann_date")),
                "report_type": r.get("report_type"),
                "update_flag": r.get("update_flag"),
                "total_revenue": _to_decimal(r.get("total_revenue")),
                "revenue": _to_decimal(r.get("revenue")),
                "oper_cost": _to_decimal(r.get("oper_cost")),
                "operate_profit": _to_decimal(r.get("operate_profit")),
                "total_profit": _to_decimal(r.get("total_profit")),
                "n_income": _to_decimal(r.get("n_income")),
                "n_income_attr_p": _to_decimal(r.get("n_income_attr_p")),
                "sell_exp": _to_decimal(r.get("sell_exp")),
                "admin_exp": _to_decimal(r.get("admin_exp")),
            }
            for r in rows
        ]
    )
    return {"ts_code": ts_code, "synced": len(rows), "table": "income_statements", "postgres_synced": synced}


def sync_balance_sheet(ts_code: str, start_date: date | None = None, end_date: date | None = None) -> dict[str, Any]:
    rows = config_service.make_system_tushare_client().get_balance_sheet(ts_code=ts_code, start_date=start_date, end_date=end_date)
    synced = _FUNDAMENTAL_STORE.upsert_balance_sheets(
        [
            {
                "ts_code": r.get("ts_code"),
                "end_date": _to_date(r.get("end_date")),
                "ann_date": _to_date(r.get("ann_date")),
                "report_type": r.get("report_type"),
                "update_flag": r.get("update_flag"),
                "total_assets": _to_decimal(r.get("total_assets")),
                "total_liab": _to_decimal(r.get("total_liab")),
                "total_hldr_eqy_inc_min_int": _to_decimal(r.get("total_hldr_eqy_inc_min_int")),
                "money_cap": _to_decimal(r.get("money_cap")),
                "accounts_receiv": _to_decimal(r.get("accounts_receiv")),
                "inventories": _to_decimal(r.get("inventories")),
                "total_cur_assets": _to_decimal(r.get("total_cur_assets")),
                "total_cur_liab": _to_decimal(r.get("total_cur_liab")),
                "undistr_porfit": _to_decimal(r.get("undistr_porfit")),
                "surplus_rese": _to_decimal(r.get("surplus_rese")),
                "fix_assets": _to_decimal(r.get("fix_assets")),
            }
            for r in rows
        ]
    )
    return {"ts_code": ts_code, "synced": len(rows), "table": "balance_sheets", "postgres_synced": synced}


def sync_cashflow(ts_code: str, start_date: date | None = None, end_date: date | None = None) -> dict[str, Any]:
    rows = config_service.make_system_tushare_client().get_cashflow(ts_code=ts_code, start_date=start_date, end_date=end_date)
    synced = _FUNDAMENTAL_STORE.upsert_cashflow_statements(
        [
            {
                "ts_code": r.get("ts_code"),
                "end_date": _to_date(r.get("end_date")),
                "ann_date": _to_date(r.get("ann_date")),
                "report_type": r.get("report_type"),
                "update_flag": r.get("update_flag"),
                "n_cashflow_act": _to_decimal(r.get("n_cashflow_act")),
                "n_cashflow_inv_act": _to_decimal(r.get("n_cashflow_inv_act")),
                "n_cash_flows_fnc_act": _to_decimal(r.get("n_cash_flows_fnc_act")),
                "c_fr_sale_sg": _to_decimal(r.get("c_fr_sale_sg")),
                "free_cashflow": _to_decimal(r.get("free_cashflow")),
                "depr_fa_coga_dpba": _to_decimal(r.get("depr_fa_coga_dpba")),
            }
            for r in rows
        ]
    )
    return {"ts_code": ts_code, "synced": len(rows), "table": "cashflow_statements", "postgres_synced": synced}


def sync_fundamentals_for_codes(
    ts_codes: list[str],
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    include_income: bool = True,
    include_balance: bool = True,
    include_cashflow: bool = True,
    workers: int | None = None,
) -> dict[str, Any]:
    codes = list(dict.fromkeys(str(code).strip().upper() for code in ts_codes if str(code).strip()))
    worker_count = _parallel_workers(workers)

    def run_one(ts_code: str) -> dict[str, Any]:
        entry: dict[str, Any] = {"ts_code": ts_code, "ok": True}
        for key, fn, enabled in [
            ("income", sync_income, include_income),
            ("balance_sheet", sync_balance_sheet, include_balance),
            ("cashflow", sync_cashflow, include_cashflow),
        ]:
            if not enabled:
                continue
            try:
                result = fn(ts_code=ts_code, start_date=start_date, end_date=end_date)
                entry[f"{key}_synced"] = result.get("synced", 0)
            except Exception as exc:  # noqa: BLE001
                entry["ok"] = False
                entry[f"{key}_error"] = str(exc)[:300]
        return entry

    # 并行/串行收集折入共享原语 run_parallel_pool(CONSOLIDATE-001 P3g 叶子并池):
    # worker_count<=1 → 原语串行(输入序、run_one 直调);>1 → 原语 bounded 池(同 max_workers)。
    # on_error 复刻原 {"ts_code","ok":False,"error":str(exc)[:300]};result_order="preserve" = 原 input 序 last-write-wins。
    # codes 已 dedup(dict.fromkeys)→ 无重复键;每 code 必有结果(原 "missing result" fallback 在两路均不可达、等价删)。
    results = run_parallel_pool(
        codes,
        run_one,
        worker_count=worker_count,
        on_error=lambda code, exc: {"ts_code": code, "ok": False, "error": str(exc)[:300]},
        result_order="preserve",
    )
    return {
        "ts_code_count": len(codes),
        "parallel_workers": worker_count,
        "ok_count": sum(1 for item in results if item.get("ok")),
        "failed_count": sum(1 for item in results if not item.get("ok")),
        "results": results,
    }


def list_income(ts_code: str, limit: int = 12) -> list[dict[str, Any]]:
    return _FUNDAMENTAL_STORE.list_income_statements(ts_code=ts_code, limit=limit)


def list_balance_sheet(ts_code: str, limit: int = 12) -> list[dict[str, Any]]:
    return _FUNDAMENTAL_STORE.list_balance_sheets(ts_code=ts_code, limit=limit)


def list_cashflow(ts_code: str, limit: int = 12) -> list[dict[str, Any]]:
    return _FUNDAMENTAL_STORE.list_cashflow_statements(ts_code=ts_code, limit=limit)


# --------------------------------- cache freshness ---------------------------

CACHE_RULES: dict[str, dict[str, Any]] = {
    "daily_quotes": {"date_col": "trade_date", "max_age_days": 1, "store": "timescale"},
    "daily_basic": {"date_col": "trade_date", "max_age_days": 1, "store": "timescale"},
    "financial_indicators": {"date_col": "end_date", "max_age_days": 100},
    "income_statements": {"date_col": "end_date", "max_age_days": 100},
    "balance_sheets": {"date_col": "end_date", "max_age_days": 100},
    "cashflow_statements": {"date_col": "end_date", "max_age_days": 100},
}


def _latest_cache_date(table: str, ts_code: str) -> date | None:
    if table == "daily_quotes":
        return _TIMESCALE_STORE.latest_quote_date(ts_code=ts_code)
    if table == "daily_basic":
        return _TIMESCALE_STORE.latest_daily_basic_date(ts_code=ts_code)
    return _FUNDAMENTAL_STORE.latest_date(table=table, ts_code=ts_code)


def cache_status(ts_code: str) -> dict[str, Any]:
    """对一只股票，给出各张缓存表的 latest 日期与是否过期（按经验值）。"""
    today = date.today()
    result: dict[str, Any] = {"ts_code": ts_code, "today": today.isoformat(), "tables": {}}
    for table, rule in CACHE_RULES.items():
        latest = _latest_cache_date(table, ts_code)
        stale = True
        age_days: int | None = None
        if latest is not None:
            age_days = (today - latest).days
            stale = age_days > rule["max_age_days"]
        result["tables"][table] = {
            "latest": latest.isoformat() if isinstance(latest, date) else None,
            "max_age_days": rule["max_age_days"],
            "age_days": age_days,
            "stale": stale,
        }
    return result
