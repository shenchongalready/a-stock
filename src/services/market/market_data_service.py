from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError, as_completed
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Iterable

from src.repositories.fundamental_store import FundamentalStore
from src.repositories.timescale_store import TimescaleHistoricalStore
from src.repositories.mootdx_provider import MootdxProviderError
from src.services.data_sync.unit_runner import run_parallel_pool
from src.services.ops import config_service
from src.services.providers.mootdx_quote_service import fetch_mootdx_daily_quotes
from src.services.stock.stock_metadata_service import get_stock_metadata, upsert_stock_basic_metadata

logger = logging.getLogger(__name__)
_TIMESCALE_STORE = TimescaleHistoricalStore()
_FUNDAMENTAL_STORE = FundamentalStore()


def _parallel_workers(value: int | None = None) -> int:
    return config_service.get_system_tushare_parallel_workers(value)


def _sync_market_data_for_code(
    ts_code: str,
    *,
    start_date: date | None,
    end_date: date,
    history_start: date | None = None,
    sync_daily: bool = True,
    sync_basic: bool = True,
    sync_adj: bool = True,
) -> dict[str, Any]:
    entry: dict[str, Any] = {"ts_code": ts_code, "ok": True}
    if sync_daily:
        try:
            start = history_start or start_date
            if history_start is not None:
                latest = latest_trade_date(ts_code, "daily_quotes")
                if latest is not None and latest >= history_start:
                    start = latest + timedelta(days=1)
            if start is None or start <= end_date:
                r = sync_daily_quotes(ts_code=ts_code, start_date=start, end_date=end_date)
                entry["daily_quotes_synced"] = r["synced"]
            else:
                entry["daily_quotes_synced"] = 0
        except Exception as exc:  # noqa: BLE001
            entry["ok"] = False
            entry["daily_quotes_error"] = str(exc)
            logger.warning("sync daily_quotes failed ts_code=%s err=%s", ts_code, exc)
    if sync_basic:
        try:
            start = history_start or start_date
            if history_start is not None:
                latest = latest_trade_date(ts_code, "daily_basic")
                if latest is not None and latest >= history_start:
                    start = latest + timedelta(days=1)
            if start is None or start <= end_date:
                r = sync_daily_basic(ts_code=ts_code, start_date=start, end_date=end_date)
                entry["daily_basic_synced"] = r["synced"]
            else:
                entry["daily_basic_synced"] = 0
        except Exception as exc:  # noqa: BLE001
            entry["ok"] = False
            entry["daily_basic_error"] = str(exc)
            logger.warning("sync daily_basic failed ts_code=%s err=%s", ts_code, exc)
    if sync_adj:
        try:
            start = history_start or start_date
            if history_start is not None:
                latest = latest_trade_date(ts_code, "adj_factors")
                if latest is not None and latest >= history_start:
                    start = latest + timedelta(days=1)
            if start is None or start <= end_date:
                r = sync_adj_factor(ts_code=ts_code, start_date=start, end_date=end_date)
                entry["adj_factors_synced"] = r["synced"]
            else:
                entry["adj_factors_synced"] = 0
        except Exception as exc:  # noqa: BLE001
            entry["ok"] = False
            entry["adj_factors_error"] = str(exc)
            logger.warning("sync adj_factors failed ts_code=%s err=%s", ts_code, exc)
    return entry


def _parse_date(value: Any) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    text = str(value)
    for fmt in ("%Y%m%d", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _decimal(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    return Decimal(str(value))


def _daily_quote_payload(row: dict[str, Any], *, trade_date: date | None = None) -> dict[str, Any]:
    return {
        "ts_code": row.get("ts_code"),
        "trade_date": trade_date or _parse_date(row.get("trade_date")),
        "open": _decimal(row.get("open")),
        "high": _decimal(row.get("high")),
        "low": _decimal(row.get("low")),
        "close": _decimal(row.get("close")),
        "pre_close": _decimal(row.get("pre_close")),
        "pct_chg": _decimal(row.get("pct_chg")),
        "vol": _decimal(row.get("vol")),
        "amount": _decimal(row.get("amount")),
    }


def _daily_basic_payload(row: dict[str, Any], *, trade_date: date | None = None) -> dict[str, Any]:
    return {
        "ts_code": row.get("ts_code"),
        "trade_date": trade_date or _parse_date(row.get("trade_date")),
        "close": _decimal(row.get("close")),
        "turnover_rate": _decimal(row.get("turnover_rate")),
        "turnover_rate_f": _decimal(row.get("turnover_rate_f")),
        "volume_ratio": _decimal(row.get("volume_ratio")),
        "pe": _decimal(row.get("pe")),
        "pe_ttm": _decimal(row.get("pe_ttm")),
        "pb": _decimal(row.get("pb")),
        "ps": _decimal(row.get("ps")),
        "ps_ttm": _decimal(row.get("ps_ttm")),
        "dv_ratio": _decimal(row.get("dv_ratio")),
        "dv_ttm": _decimal(row.get("dv_ttm")),
        "total_share": _decimal(row.get("total_share")),
        "float_share": _decimal(row.get("float_share")),
        "free_share": _decimal(row.get("free_share")),
        "total_mv": _decimal(row.get("total_mv")),
        "circ_mv": _decimal(row.get("circ_mv")),
    }


def _adj_factor_payload(row: dict[str, Any], *, trade_date: date | None = None) -> dict[str, Any]:
    return {
        "ts_code": row.get("ts_code"),
        "trade_date": trade_date or _parse_date(row.get("trade_date")),
        "adj_factor": _decimal(row.get("adj_factor")),
    }


def sync_stock_basic(list_status: str = "L") -> dict[str, Any]:
    rows = config_service.make_system_tushare_client().get_stock_basic(list_status=list_status)
    payload = [{**row, "list_date": _parse_date(row.get("list_date")), "list_status": list_status} for row in rows]
    synced = upsert_stock_basic_metadata(payload)
    # ORGID-PERSIST(2026-07-15):每日随 stock_basic 批量刷新巨潮 org_id(588KB 单请求·
    # hash 同跳过)。best-effort:失败不打挂 stock_basic 主流程(明日再试·读路径另有
    # write-through 兜底),结果诚实随返回。
    try:
        from src.services.providers.cninfo_org_id_service import refresh_org_ids_from_bulk

        org_id_refresh: dict[str, Any] = refresh_org_ids_from_bulk()
    except Exception as exc:  # noqa: BLE001
        logger.warning("cninfo org_id bulk refresh failed: %s", exc)
        org_id_refresh = {"skipped": False, "error": str(exc)[:200]}
    return {
        "synced": synced,
        "table": "stock_metadata",
        "source": "tushare.stock_basic",
        "org_id_refresh": org_id_refresh,
    }


def sync_daily_quotes(ts_code: str, start_date: date | None = None, end_date: date | None = None) -> dict[str, Any]:
    source = "tushare.daily"
    fallback_used = False
    try:
        rows = config_service.make_system_tushare_client().get_daily_quotes(ts_code=ts_code, start_date=start_date, end_date=end_date)
    except Exception as exc:  # noqa: BLE001
        logger.warning("tushare daily quotes unavailable ts_code=%s fallback=mootdx error=%s", ts_code, exc)
        try:
            rows = fetch_mootdx_daily_quotes(ts_code=ts_code, start_date=start_date, end_date=end_date)
        except MootdxProviderError as fallback_exc:
            raise exc from fallback_exc
        source = "mootdx.tdx_tcp.daily"
        fallback_used = True
    timescale_rows = [_daily_quote_payload(row) for row in rows]
    timescale_synced = _TIMESCALE_STORE.upsert_daily_quotes(
        timescale_rows,
        ingest_batch_id=f"sync_daily_quotes:{ts_code}:{datetime.now().isoformat(timespec='seconds')}",
    )
    return {
        "ts_code": ts_code,
        "synced": len(rows),
        "table": "daily_quotes",
        "timescale_table": "ts_daily_quotes",
        "timescale_synced": timescale_synced,
        "source": source,
        "fallback_used": fallback_used,
    }


def sync_daily_basic(ts_code: str, start_date: date | None = None, end_date: date | None = None) -> dict[str, Any]:
    rows = config_service.make_system_tushare_client().get_daily_basic(ts_code=ts_code, start_date=start_date, end_date=end_date)
    timescale_synced = _TIMESCALE_STORE.upsert_daily_basic(
        [_daily_basic_payload(row) for row in rows],
        ingest_batch_id=f"sync_daily_basic:{ts_code}:{datetime.now().isoformat(timespec='seconds')}",
    )
    return {
        "ts_code": ts_code,
        "synced": len(rows),
        "table": "daily_basic",
        "timescale_table": "ts_daily_basic",
        "timescale_synced": timescale_synced,
    }


def sync_adj_factor(ts_code: str, start_date: date | None = None, end_date: date | None = None) -> dict[str, Any]:
    rows = config_service.make_system_tushare_client().get_adj_factor(ts_code=ts_code, start_date=start_date, end_date=end_date)
    timescale_synced = _TIMESCALE_STORE.upsert_adj_factors(
        [_adj_factor_payload(row) for row in rows],
        ingest_batch_id=f"sync_adj_factor:{ts_code}:{datetime.now().isoformat(timespec='seconds')}",
    )
    return {
        "ts_code": ts_code,
        "synced": len(rows),
        "table": "adj_factors",
        "timescale_table": "ts_adj_factors",
        "timescale_synced": timescale_synced,
    }


def sync_financial_indicator(ts_code: str, start_date: date | None = None, end_date: date | None = None) -> dict[str, Any]:
    rows = config_service.make_system_tushare_client().get_financial_indicator(ts_code=ts_code, start_date=start_date, end_date=end_date)
    payload = [
        {
            "ts_code": row.get("ts_code"),
            "end_date": _parse_date(row.get("end_date")),
            "ann_date": _parse_date(row.get("ann_date")),
            "report_type": row.get("report_type"),
            "update_flag": row.get("update_flag"),
            "roe": _decimal(row.get("roe")),
            "grossprofit_margin": _decimal(row.get("grossprofit_margin")),
            "netprofit_margin": _decimal(row.get("netprofit_margin")),
            "debt_to_assets": _decimal(row.get("debt_to_assets")),
            "current_ratio": _decimal(row.get("current_ratio")),
            "quick_ratio": _decimal(row.get("quick_ratio")),
            "eps": _decimal(row.get("eps")),
            "bps": _decimal(row.get("bps")),
            "ocfps": _decimal(row.get("ocfps")),
        }
        for row in rows
    ]
    synced = _FUNDAMENTAL_STORE.upsert_financial_indicators(payload)
    return {"ts_code": ts_code, "synced": len(rows), "table": "financial_indicators", "postgres_synced": synced}


def latest_trade_date(ts_code: str, table: str = "daily_quotes") -> date | None:
    """返回 Timescale 中该 ts_code 在 table 表里的最大 trade_date。

    用于增量同步：下次只拉 `latest+1 → today`，避免重复请求。
    """
    if table not in {"daily_quotes", "daily_basic", "adj_factors"}:
        raise ValueError(f"unsupported table: {table}")
    if table == "daily_quotes":
        return _TIMESCALE_STORE.latest_quote_date(ts_code=ts_code)
    if table == "daily_basic":
        return _TIMESCALE_STORE.latest_daily_basic_date(ts_code=ts_code)
    return _TIMESCALE_STORE.latest_adj_factor_date(ts_code=ts_code)


def bulk_backfill(
    ts_codes: Iterable[str],
    *,
    years: int = 3,
    sync_daily: bool = True,
    sync_basic: bool = True,
    sync_adj: bool = True,
    sleep_seconds: float = 0.1,
    end_date: date | None = None,
    workers: int | None = None,
) -> dict[str, Any]:
    """一次性把多只股票的 daily_quotes / daily_basic 历史回填若干年。

    - `years=3`：从 `today - 3年 * 365天` 开始；如果本地已有数据，会自动跳到 `latest+1`。
    - `sleep_seconds`：每只股票之间停一会儿，避免被中转站限流。
    - 异常会被吞掉，单只失败不影响后面的股票。
    """
    today = end_date or date.today()
    history_start = today - timedelta(days=365 * years)
    ts_codes = list(dict.fromkeys(ts_codes))  # 去重保留顺序
    worker_count = _parallel_workers(workers)
    if worker_count <= 1:
        results = []
        for idx, ts_code in enumerate(ts_codes, start=1):
            entry = _sync_market_data_for_code(
                ts_code,
                start_date=None,
                end_date=today,
                history_start=history_start,
                sync_daily=sync_daily,
                sync_basic=sync_basic,
                sync_adj=sync_adj,
            )
            results.append(entry)
            logger.info("bulk_backfill progress %d/%d ts_code=%s ok=%s", idx, len(ts_codes), ts_code, entry.get("ok"))
            if sleep_seconds > 0 and idx < len(ts_codes):
                time.sleep(sleep_seconds)
    else:
        def _run_one(ts_code: str) -> dict[str, Any]:
            return _sync_market_data_for_code(
                ts_code,
                start_date=None,
                end_date=today,
                history_start=history_start,
                sync_daily=sync_daily,
                sync_basic=sync_basic,
                sync_adj=sync_adj,
            )

        # 仅并行分支折入共享原语 run_parallel_pool(CONSOLIDATE-001 P3g 市场数据叶子);serial(worker_count<=1)**原样保留**
        # ——含 time.sleep(sleep_seconds) 限速,原语 serial 路无 sleep、硬折会丢限速 → 范式 A 只共享 pool。
        # on_error 复刻原 str(exc)(**不截断**、与 fundamental 的 [:300] 不同);result_order="preserve" = 原 input 序 last-write-wins。
        # progress 回调保 count 心跳 done/total、丢 per-code ts_code/ok=(有意观测降级:原语封顶后回调拿不到 result;
        # ok 仍全在返回的 results/failed 里)。每 code 必有结果 → 原 "missing result" fallback 不可达、等价删。
        results = run_parallel_pool(
            ts_codes,
            _run_one,
            worker_count=worker_count,
            on_error=lambda code, exc: {"ts_code": code, "ok": False, "error": str(exc)},
            result_order="preserve",
            progress=lambda done, total, _label: logger.info("bulk_backfill progress %d/%d", done, total),
        )

    failed: list[dict[str, Any]] = []
    for entry in results:
        if entry.get("ok"):
            continue
        for key, value in entry.items():
            if key.endswith("_error"):
                failed.append({"ts_code": entry["ts_code"], "stage": key.removesuffix("_error"), "error": str(value)})

    return {
        "ts_code_count": len(ts_codes),
        "start_date": history_start.isoformat(),
        "end_date": today.isoformat(),
        "parallel_workers": worker_count,
        "total_daily_quotes_synced": sum(int(r.get("daily_quotes_synced") or 0) for r in results),
        "total_daily_basic_synced": sum(int(r.get("daily_basic_synced") or 0) for r in results),
        "total_adj_factors_synced": sum(int(r.get("adj_factors_synced") or 0) for r in results),
        "ok_count": sum(1 for r in results if r["ok"]),
        "failed_count": len(failed),
        "failed": failed,
        "details": results,
    }


def sync_holding_market_data(
    portfolio_id: int | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    *,
    account_id: int | None = None,
    ts_codes: list[str] | None = None,
    workers: int | None = None,
    progress_callback: Any | None = None,
    cancel_check: Any | None = None,
) -> dict[str, Any]:
    if portfolio_id is not None:
        raise ValueError("legacy Portfolio holding market sync is retired; use account_id with explicit ts_codes")
    normalized_codes = sorted({str(code).strip().upper() for code in (ts_codes or []) if str(code).strip()})
    if not normalized_codes:
        raise ValueError("ts_codes is required for account-scoped holding market sync")
    end = end_date or date.today()
    worker_count = _parallel_workers(workers)
    total = len(normalized_codes)
    if progress_callback:
        progress_callback(0, total, "holding market sync prepared")
    if worker_count <= 1:
        results = []
        for idx, ts_code in enumerate(normalized_codes, start=1):
            if cancel_check and cancel_check():
                return {"cancelled": True, "portfolio_id": None, "account_id": account_id, "ts_codes": normalized_codes, "results": results}
            results.append(
                _sync_market_data_for_code(
                    ts_code,
                    start_date=start_date,
                    end_date=end,
                    sync_daily=True,
                    sync_basic=True,
                    sync_adj=True,
                )
            )
            if progress_callback:
                progress_callback(idx, total, f"{ts_code} done")
    else:
        results_by_code: dict[str, dict[str, Any]] = {}
        next_index = 0
        completed = 0
        with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="tushare-holding-sync") as executor:
            futures: dict[Any, str] = {}

            def submit_more() -> None:
                nonlocal next_index
                while next_index < len(normalized_codes) and len(futures) < worker_count:
                    if cancel_check and cancel_check():
                        return
                    code = normalized_codes[next_index]
                    next_index += 1
                    futures[
                        executor.submit(
                            _sync_market_data_for_code,
                            code,
                            start_date=start_date,
                            end_date=end,
                            sync_daily=True,
                            sync_basic=True,
                            sync_adj=True,
                        )
                    ] = code
                    if progress_callback:
                        progress_callback(completed, total, f"{code} queued")

            submit_more()
            while futures:
                if cancel_check and cancel_check():
                    executor.shutdown(wait=False, cancel_futures=True)
                    return {
                        "cancelled": True,
                        "portfolio_id": None,
                        "account_id": account_id,
                        "ts_codes": normalized_codes,
                        "results": [results_by_code[k] for k in normalized_codes if k in results_by_code],
                    }
                try:
                    done_iter = as_completed(list(futures), timeout=1.0)
                    future = next(done_iter)
                except TimeoutError:
                    continue
                else:
                    ts_code = futures.pop(future)
                    try:
                        entry = future.result()
                    except Exception as exc:  # noqa: BLE001
                        entry = {"ts_code": ts_code, "ok": False, "error": str(exc)}
                    results_by_code[ts_code] = entry
                    completed += 1
                    if progress_callback:
                        progress_callback(completed, total, f"{ts_code} done")
                    submit_more()
        results = [results_by_code.get(code, {"ts_code": code, "ok": False, "error": "missing result"}) for code in normalized_codes]
    return {
        "portfolio_id": None,
        "account_id": account_id,
        "ts_codes": normalized_codes,
        "parallel_workers": worker_count,
        "results": results,
        "ok_count": sum(1 for item in results if item.get("ok")),
        "failed_count": sum(1 for item in results if not item.get("ok")),
    }


def get_stock_basic(ts_code: str) -> dict[str, Any] | None:
    return get_stock_metadata(ts_code)


def list_daily_quotes(ts_code: str, limit: int = 30) -> list[dict[str, Any]]:
    # ⑳ 今日页 spark:指数码走 ts_index_daily(腾讯)、个股仍 ts_daily_quotes(Tushare)。局部 import 防环。
    from src.services.market.index_daily_service import is_index_code

    if is_index_code(ts_code):
        return _TIMESCALE_STORE.list_index_daily(ts_code=ts_code, limit=limit)
    return _TIMESCALE_STORE.list_daily_quotes(ts_code=ts_code, limit=limit)


def latest_daily_quote_by_codes(ts_codes: list[str]) -> dict[str, dict[str, Any]]:
    """批量版「每 code 最新 1 行日线」(消 per-code N+1;PM-3b 4-A)。返回 {ts_code: 最新行}。"""
    return _TIMESCALE_STORE.latest_daily_quote_by_codes(ts_codes=ts_codes)


def list_daily_basic(ts_code: str, limit: int = 30) -> list[dict[str, Any]]:
    return _TIMESCALE_STORE.list_daily_basic(ts_code=ts_code, limit=limit)


def list_adj_factors(ts_code: str, limit: int = 30) -> list[dict[str, Any]]:
    return _TIMESCALE_STORE.list_adj_factors(ts_code=ts_code, limit=limit)


def list_financial_indicators(ts_code: str, limit: int = 12) -> list[dict[str, Any]]:
    return _FUNDAMENTAL_STORE.list_financial_indicators(ts_code=ts_code, limit=limit)
