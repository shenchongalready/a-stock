from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from math import sqrt
from statistics import mean, pstdev
from typing import Any, Callable

import numpy as np
import pandas as pd

from src.config import tca_config as tca_cfg
from src.infrastructure.task_queue import enqueue_task_run
from src.repositories.timescale_store import TimescaleAnalyticsStore
from src.quant.backtest.models import TradeRecord
from src.quant.backtest.validation import (
    bootstrap_sharpe_ci,
    monte_carlo_test,
    trade_net_pnl,
    walk_forward_analysis,
)
from src.quant.data_adapter import market_rows_to_panel
from src.quant.tca.backtest import backtest_trade_cost, summarize_cost_events
from src.services.data_sync.task_run_service import create_task_run, get_task_run, mark_task_failed
from src.services.market.price_limit import limit_hit_threshold_frac
from src.services.market.tradable_universe_service import filter_tradable_codes
from src.services.stock.quant_backtest_market import field_panel, load_quant_backtest_rows
from src.utils.dates import flexible_date_value as _date_value


BACKTEST_SOURCE = "vibe_fusion_a3"
BACKTEST_QUERY_VERSION = "backtest_a3_v1"
DEFAULT_SEED = 42
COMMISSION_RATE = 0.0003
STAMP_TAX_RATE = 0.0005
SLIPPAGE_RATE = 0.0005
_ANALYTICS_STORE = TimescaleAnalyticsStore()

ProgressCallback = Callable[[int, int, str], None]
CancelCheck = Callable[[], bool]


def enqueue_backtest_run(
    *,
    payload: dict[str, Any],
    created_by_user_id: int | None = None,
    account_id: int | None = None,
    idempotency_key: str | None = None,
    dispatch: bool = True,
) -> dict[str, Any]:
    request = _backtest_payload(payload)
    task = create_task_run(
        task_type="quant.backtest_run",
        payload=request,
        idempotency_key=idempotency_key,
        created_by_user_id=created_by_user_id,
        account_id=account_id,
        max_retries=0,
        timeout_seconds=int(payload.get("timeout_seconds") or 1800),
    )
    dispatch_result = None
    if dispatch and task.get("status") == "queued":
        try:
            dispatch_result = enqueue_task_run(int(task["id"]))
        except Exception as exc:  # noqa: BLE001
            mark_task_failed(int(task["id"]), error_code="DISPATCH_FAILED", error_summary=str(exc))
            raise
    return {"task": get_task_run(int(task["id"])) or task, "dispatch": dispatch_result}


def run_backtest(
    payload: dict[str, Any],
    *,
    progress_callback: ProgressCallback | None = None,
    cancel_check: CancelCheck | None = None,
) -> dict[str, Any]:
    request = _backtest_payload(payload)
    tradable_filter = _tradable_filter_for_backtest(request["ts_codes"], as_of_date=request["end_date"])
    request["tradable_universe"] = tradable_filter
    request["ts_codes"] = list(tradable_filter.get("ts_codes") or [])
    if not request["ts_codes"]:
        raise ValueError("no tradable symbols remain after tradable universe filter")
    if progress_callback:
        progress_callback(0, 4, "backtest payload prepared")
    loaded = load_market_rows(
        ts_codes=request["ts_codes"],
        start_date=request["start_date"],
        end_date=request["end_date"],
        lookback_days=max(10, int(request["params"]["slow"]) + 5),
        max_symbols=request["max_symbols"],
        include_meta=True,
    )
    if isinstance(loaded, dict):
        rows = list(loaded.get("rows") or [])
        market_meta = dict(loaded.get("meta") or {})
    else:  # compatibility for external test seams; production loader always returns metadata
        rows = list(loaded or [])
        market_meta = {
            "signal_price_basis": "qfq",
            "execution_price_basis": "raw",
            "degraded": False,
            "degrade_reasons": [],
            "dropped_symbol_count": 0,
            "missing_adj_factor_rows": 0,
        }
    if not rows:
        return _degraded_quant_result(request, market_meta, "no eligible qfq market rows")
    panel = market_rows_to_panel(rows)
    signal_close = field_panel(rows, "close_adj")
    if signal_close.empty:
        return _degraded_quant_result(request, market_meta, "qfq signal close is unavailable")
    limit_frames = _limit_frames_from_rows(rows)
    name_map = {str(r.get("ts_code") or "").upper(): str(r.get("name") or "") for r in rows}
    if progress_callback:
        progress_callback(1, 4, "market rows loaded")
    if cancel_check and cancel_check():
        return {"cancelled": True, "stage": "market rows loaded"}
    result = _run_ma_cross_long_only(
        panel=panel,
        signal_close=signal_close,
        limit_frames=limit_frames,
        name_map=name_map,
        request=request,
    )
    result["degraded"] = bool(market_meta.get("degraded"))
    result["degrade_reasons"] = market_meta.get("degrade_reasons") or []
    result["market_data_meta"] = market_meta
    result["run_card"]["market_data_meta"] = market_meta
    result["metadata"]["market_data_meta"] = market_meta
    if progress_callback:
        progress_callback(2, 4, "strategy simulated")
    if cancel_check and cancel_check():
        return {"cancelled": True, "stage": "strategy simulated"}
    result["timescale_synced"] = _persist_backtest_result(result)
    if progress_callback:
        progress_callback(4, 4, "backtest persisted")
    return result


def _degraded_quant_result(request: dict[str, Any], market_meta: dict[str, Any], reason: str) -> dict[str, Any]:
    reasons = list(market_meta.get("degrade_reasons") or [])
    if not reasons:
        reasons.append({"stage": "adj_factor_coverage", "reason": reason})
    ts_codes = list(request.get("ts_codes") or [])
    return {
        "ok": False,
        "ts_code": ts_codes[0] if len(ts_codes) == 1 else "A_SHARE_BASKET",
        "strategy": request.get("strategy"),
        "params": request.get("params") or {},
        "summary": {"samples": 0, "trades": 0, "win_rate": 0.0, "note": reason},
        "equity_curve": [],
        "trades": [],
        "degraded": True,
        "degrade_reasons": reasons,
        "market_data_meta": {**market_meta, "degraded": True, "degrade_reasons": reasons},
    }


def get_backtest_run(run_id: str) -> dict[str, Any] | None:
    runs = _ANALYTICS_STORE.list_backtest_runs(run_id=run_id, limit=1)
    if not runs:
        return None
    run = dict(runs[0])
    points = _ANALYTICS_STORE.list_backtest_equity_points(run_id=str(run["run_id"]), limit=5000)
    run["equity_curve"] = [
        {
            "date": str(point.get("point_date"))[:10],
            "equity": _float(point.get("equity")),
            "drawdown": _float(point.get("drawdown")),
        }
        for point in points
    ]
    metadata = _json_dict(run.get("metadata"))
    validation = metadata.get("validation") if isinstance(metadata.get("validation"), dict) else {}
    contract = _contract_validation_fields(validation)
    run.update(contract)
    if "run_card" in metadata:
        run["run_card"] = metadata["run_card"]
    run["final_value"] = _float(run.get("final_equity"))
    run["trade_count"] = int(run.get("trades") or 0)
    return run


# 列表摘要字段:只暴露卡片所需,**不泄** metadata/ingest_batch_id/source/wins 等大 blob/内部列。
_BACKTEST_SUMMARY_FLOATS = ("win_rate", "total_return", "annual_return", "max_drawdown", "sharpe", "final_equity")


def _backtest_run_summary(run: dict[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "run_id": run.get("run_id"),
        "run_at": run.get("run_at"),
        "ts_code": run.get("ts_code"),
        "strategy": run.get("strategy"),
        "params": _json_dict(run.get("params")),
        "start_date": run.get("start_date"),
        "end_date": run.get("end_date"),
        "samples": int(run.get("samples") or 0),
        "trades": int(run.get("trades") or 0),
    }
    for key in _BACKTEST_SUMMARY_FLOATS:
        summary[key] = _float(run.get(key))
    return summary


def list_backtest_runs_page(
    *,
    ts_code: str | None = None,
    status: str | None = None,
    limit: int = 20,
    offset: int = 0,
    run_ids: list[str] | None = None,
) -> dict[str, Any]:
    """回测历史分页列表(摘要 + total,用于列表页)。

    ``ts_backtest_runs`` 只持久化**成功**的回测(语义等价 status=completed);失败/在飞的 run
    不落此表、走 ``GET /quant/backtest/runs/{run_id}`` 的 task 分支或任务端点。故:
    - ``status`` 为空或 completed → 正常返回已完成回测;
    - ``status`` 非空且 ≠ completed → **诚实返回空**(rows=[]、total=0),不假装有数据。
    ``ts_code`` 大写归一。rows 只含摘要字段(见 _backtest_run_summary),不泄 metadata/ingest_batch_id。
    """
    limit = int(limit)
    offset = int(offset)
    code = ts_code.upper() if ts_code else None
    if status and status.strip().lower() != "completed":
        return {"rows": [], "total": 0, "limit": limit, "offset": offset}
    runs = _ANALYTICS_STORE.list_backtest_runs(ts_code=code, run_ids=run_ids, limit=limit, offset=offset)
    total = _ANALYTICS_STORE.count_backtest_runs(ts_code=code, run_ids=run_ids)
    return {
        "rows": [_backtest_run_summary(run) for run in runs],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def _tradable_filter_for_backtest(ts_codes: list[str], *, as_of_date: date) -> dict[str, Any]:
    try:
        return filter_tradable_codes(ts_codes, as_of_date=as_of_date, require_entry=True)
    except Exception:  # noqa: BLE001
        codes = _normalize_codes(ts_codes)
        return {
            "as_of_date": as_of_date.isoformat(),
            "before_count": len(codes),
            "after_count": len(codes),
            "filtered_count": 0,
            "ts_codes": codes,
            "statuses": [],
            "reason": "tradable_check_unavailable",
        }


def get_backtest_run_creator(run_id: str) -> int | None:
    """CA3 BE-P0-01:ts_backtest_runs 无属主列——经产出该 run 的 task(result->>'run_id')
    反查创建人。无 task 记录(历史直跑形)= None(视作无主·route 层按任务详情口径:
    非 admin 404)。"""
    from src.infrastructure.postgres import fetch_one

    # tenant-ok: run_id 属主反查本体(取 created_by_user_id 供 route 层归属校验·非数据读点)
    row = fetch_one(
        """
        SELECT created_by_user_id FROM task_runs
        WHERE task_type = 'quant.backtest_run' AND result->>'run_id' = :run_id
        ORDER BY id DESC LIMIT 1
        """,
        {"run_id": str(run_id)},
    )
    value = (row or {}).get("created_by_user_id")
    return int(value) if value is not None else None


def list_user_backtest_run_ids(user_id: int) -> list[str]:
    """CA3 BE-P0-01:该用户产出的全部 run_id(list 端点 per-user 白名单·一条查询)。"""
    from src.infrastructure.postgres import fetch_all

    rows = fetch_all(
        """
        SELECT DISTINCT result->>'run_id' AS run_id FROM task_runs
        WHERE task_type = 'quant.backtest_run'
          AND created_by_user_id = :user_id
          AND result->>'run_id' IS NOT NULL
        """,
        {"user_id": int(user_id)},
    )
    return [str(row["run_id"]) for row in rows if row.get("run_id")]


def get_backtest_run_or_task(identifier: str) -> dict[str, Any] | None:
    run = get_backtest_run(identifier)
    if run is not None:
        return {"kind": "backtest_run", "run": run}
    if str(identifier).isdigit():
        task = get_task_run(int(identifier))
        if task is None:
            return None
        result = task.get("result") or {}
        run_id = result.get("run_id")
        if run_id:
            run = get_backtest_run(str(run_id))
            if run is not None:
                return {"kind": "backtest_run", "run": run, "task": task}
        return {"kind": "task", "task": task}
    return None


def load_market_rows(
    *,
    ts_codes: list[str],
    start_date: date,
    end_date: date,
    lookback_days: int,
    max_symbols: int,
    include_meta: bool = False,
) -> list[dict[str, Any]] | dict[str, Any]:
    rows, meta = load_quant_backtest_rows(
        ts_codes=ts_codes,
        start_date=start_date,
        end_date=end_date,
        lookback_days=lookback_days,
        max_symbols=max_symbols,
    )
    return {"rows": rows, "meta": meta} if include_meta else rows


def _limit_frames_from_rows(rows: list[dict[str, Any]]) -> dict[str, pd.DataFrame]:
    """从 market rows 透视真实涨跌停价 → {up_limit: DataFrame, down_limit: DataFrame}(index=date、cols=ts_code)。"""
    empty = {"up_limit": pd.DataFrame(), "down_limit": pd.DataFrame()}
    frame = pd.DataFrame(list(rows))
    if frame.empty or "ts_code" not in frame.columns or "trade_date" not in frame.columns:
        return empty
    frame = frame.copy()
    frame["ts_code"] = frame["ts_code"].astype(str).str.upper()
    frame["trade_date"] = pd.to_datetime(frame["trade_date"]).dt.date
    out: dict[str, pd.DataFrame] = {}
    for col in ("up_limit", "down_limit"):
        if col not in frame.columns:
            out[col] = pd.DataFrame()
            continue
        values = frame[["trade_date", "ts_code", col]].copy()
        values[col] = pd.to_numeric(values[col], errors="coerce")
        out[col] = values.pivot_table(index="trade_date", columns="ts_code", values=col, aggfunc="last").sort_index()
    return out


def _limit_flags_panel(
    *,
    close: pd.DataFrame,
    pct_chg: pd.DataFrame,
    limit_frames: dict[str, pd.DataFrame],
    name_map: dict[str, str],
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, int]]:
    """面板涨跌停判定(**数据驱动优先**):有真实 limit 价 → close≥up_limit;无 → 板档兜底(per-列阈值)。

    返回 (limit_up, limit_down, limit_source);limit_source 统计真实价/板档兜底判定的单元格数(诚实透明)。
    """
    columns = list(close.columns)
    up_limit = limit_frames.get("up_limit", pd.DataFrame()).reindex(index=close.index, columns=columns)
    down_limit = limit_frames.get("down_limit", pd.DataFrame()).reindex(index=close.index, columns=columns)
    pct_frac = pct_chg / 100.0
    thresh = pd.Series({col: limit_hit_threshold_frac(col, name_map.get(col, "")) for col in columns})
    board_up = pct_frac.ge(thresh, axis=1)
    board_down = pct_frac.le(-thresh, axis=1)
    has_up = up_limit.notna()
    has_down = down_limit.notna()
    limit_up = close.ge(up_limit).where(has_up, board_up).fillna(False).astype(bool)
    limit_down = close.le(down_limit).where(has_down, board_down).fillna(False).astype(bool)
    valid = close.notna()
    limit_price_cells = int((has_up & valid).sum().sum())
    total_cells = int(valid.sum().sum())
    limit_source = {
        "limit_price": limit_price_cells,
        "board_tier_fallback": total_cells - limit_price_cells,
        "cells": total_cells,
    }
    return limit_up, limit_down, limit_source


def _run_ma_cross_long_only(
    *,
    panel: dict[str, pd.DataFrame],
    signal_close: pd.DataFrame,
    request: dict[str, Any],
    limit_frames: dict[str, pd.DataFrame] | None = None,
    name_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    close = panel.get("close", pd.DataFrame()).sort_index()
    if close.empty:
        raise ValueError("no market rows for backtest")
    close = close.copy()
    close.index = pd.to_datetime(close.index)
    close = close.dropna(how="all")
    signal_close = signal_close.copy()
    signal_close.index = pd.to_datetime(signal_close.index)
    signal_close = signal_close.reindex(index=close.index, columns=close.columns)
    start = request["start_date"]
    end = request["end_date"]
    params = request["params"]
    fast = int(params["fast"])
    slow = int(params["slow"])
    initial_capital = float(request["initial_capital"])
    seed = int(request["seed"])
    if fast >= slow:
        raise ValueError("fast must be smaller than slow")
    if len(signal_close) < slow + 2:
        raise ValueError("not enough market rows for backtest")

    fast_ma = signal_close.rolling(fast, min_periods=fast).mean()
    slow_ma = signal_close.rolling(slow, min_periods=slow).mean()
    signal = (fast_ma > slow_ma).astype(float).where(slow_ma.notna(), 0.0)
    pct_chg = panel.get("pct_chg", pd.DataFrame()).reindex(index=close.index, columns=close.columns)
    limit_up, limit_down, limit_source = _limit_flags_panel(
        close=close,
        pct_chg=pct_chg,
        limit_frames=limit_frames or {},
        name_map=name_map or {},
    )
    execution_start = pd.to_datetime(start)
    execution_end = pd.to_datetime(end)
    execution_close = close.loc[execution_start:execution_end]
    if execution_close.empty:
        raise ValueError("no backtest bars in requested date range")
    execution_signal = signal.reindex(index=execution_close.index, columns=execution_close.columns)
    execution_pct_chg = pct_chg.reindex(index=execution_close.index, columns=execution_close.columns)
    execution_limit_up = limit_up.reindex(index=execution_close.index, columns=execution_close.columns)
    execution_limit_down = limit_down.reindex(index=execution_close.index, columns=execution_close.columns)
    equity, trades, execution = _simulate_a_share_execution(
        signal=execution_signal,
        close=execution_close,
        high=panel.get("high", pd.DataFrame()),
        low=panel.get("low", pd.DataFrame()),
        amount=panel.get("amount", pd.DataFrame()),
        pct_chg=execution_pct_chg,
        limit_up=execution_limit_up,
        limit_down=execution_limit_down,
        initial_capital=initial_capital,
    )
    execution["limit_source"] = limit_source
    summary = _summary(equity, trades)
    ts_codes = list(close.columns)
    run_id = _run_id(request, summary)
    validation = _validation_results(
        equity=equity,
        trades=trades,
        initial_capital=initial_capital,
        seed=seed,
        validation=request["validation"],
    )
    contract_validation = _contract_validation_fields(validation)
    equity_curve = [
        {"date": str(idx.date()), "equity": float(value)}
        for idx, value in equity.items()
    ]
    run_card = {
        "query_version": BACKTEST_QUERY_VERSION,
        "source": BACKTEST_SOURCE,
        "strategy": request["strategy"],
        "params": params,
        "ts_codes": ts_codes,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "initial_capital": initial_capital,
        "seed": seed,
        "data_adapter": "src.quant.data_adapter.market_rows_to_panel",
        "validation_source": "HKUDS/Vibe-Trading agent/backtest/validation.py c2195b2fb479a9292d2291886045a1f1fc9d4927",
        "lookahead_policy": "signals are observed after close and can only be executed on the next trading day close",
        "execution_policy": "A-share executable model: signal at close, next trading day close execution, T+1 sell constraint, limit-up buy/limit-down sell blocks, commission/stamp/slippage costs",
        "market_scope": "A_SHARE_ONLY",
        "tradable_universe": request.get("tradable_universe") or {},
        "execution_assumptions": _execution_assumptions(),
        "provenance": {
            "input_rows": int(sum(frame.notna().sum().sum() for frame in [close])),
            "bar_count": int(len(equity)),
            "trade_count": len(trades),
            "tradable_before_count": int((request.get("tradable_universe") or {}).get("before_count") or len(ts_codes)),
            "tradable_after_count": int((request.get("tradable_universe") or {}).get("after_count") or len(ts_codes)),
            "blocked_orders": execution["blocked_orders"],
            "transaction_cost": execution["transaction_cost"],
        },
    }
    return {
        "ok": True,
        "run_id": run_id,
        "run_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "ts_code": ts_codes[0].upper() if len(ts_codes) == 1 else "A_SHARE_BASKET",
        "strategy": request["strategy"],
        "params": params,
        "summary": {
            **summary,
            "ts_code": ts_codes[0].upper() if len(ts_codes) == 1 else "A_SHARE_BASKET",
            "start_date": str(equity.index[0].date()),
            "end_date": str(equity.index[-1].date()),
            "samples": len(equity),
        },
        "validation": validation,
        **contract_validation,
        "monte_carlo_p_value": validation.get("monte_carlo", {}).get("p_value_sharpe"),
        "bootstrap_sharpe_ci": contract_validation["bootstrap_sharpe_ci"],
        "walk_forward_consistency": validation.get("walk_forward", {}).get("consistency_rate"),
        "run_card": run_card,
        "metadata": {"run_card": run_card, "validation": validation, "execution": execution},
        "equity_curve": equity_curve,
        "trades": [_trade_to_dict(trade) for trade in trades],
        "execution": execution,
        "source": BACKTEST_SOURCE,
    }


def _validation_results(
    *,
    equity: pd.Series,
    trades: list[TradeRecord],
    initial_capital: float,
    seed: int,
    validation: dict[str, Any],
) -> dict[str, Any]:
    return {
        "monte_carlo": monte_carlo_test(
            trades,
            initial_capital,
            n_simulations=int(validation["monte_carlo"]["n_simulations"]),
            seed=seed,
        ),
        "bootstrap": bootstrap_sharpe_ci(
            equity,
            n_bootstrap=int(validation["bootstrap"]["n_bootstrap"]),
            confidence=float(validation["bootstrap"]["confidence"]),
            seed=seed,
        ),
        "walk_forward": walk_forward_analysis(
            equity,
            trades,
            n_windows=int(validation["walk_forward"]["n_windows"]),
        ),
    }


def _execution_assumptions() -> dict[str, Any]:
    return {
        "t_plus_one": True,
        "price_basis": "close_to_close_next_trade_day_execution",
        "commission_rate_buy": COMMISSION_RATE,
        "commission_rate_sell": COMMISSION_RATE,
        "stamp_tax_rate_sell": STAMP_TAX_RATE,
        "stamp_tax_rate_sell_before_20230828": tca_cfg.TCA_STAMP_TAX_RATE_SELL_BEFORE_20230828,
        "stamp_tax_rate_sell_after_20230828": tca_cfg.TCA_STAMP_TAX_RATE_SELL_AFTER_20230828,
        "stamp_tax_cutover": tca_cfg.TCA_STAMP_TAX_CHANGE_DATE.isoformat(),
        "slippage_rate_each_side": SLIPPAGE_RATE,
        "tca_backtest_cost_mode": tca_cfg.TCA_BACKTEST_COST_MODE,
        "limit_up_buy_block": True,
        "limit_down_sell_block": True,
    }


def _simulate_a_share_execution(
    *,
    signal: pd.DataFrame,
    close: pd.DataFrame,
    limit_up: pd.DataFrame,
    limit_down: pd.DataFrame,
    initial_capital: float,
    high: pd.DataFrame | None = None,
    low: pd.DataFrame | None = None,
    amount: pd.DataFrame | None = None,
    pct_chg: pd.DataFrame | None = None,
    cost_mode: str | None = None,
) -> tuple[pd.Series, list[TradeRecord], dict[str, Any]]:
    dates = close.index
    symbols = list(close.columns)
    high = _aligned_frame(high, index=dates, columns=symbols)
    low = _aligned_frame(low, index=dates, columns=symbols)
    amount = _aligned_frame(amount, index=dates, columns=symbols)
    pct_chg = _aligned_frame(pct_chg, index=dates, columns=symbols)
    adv = amount.rolling(tca_cfg.TCA_ADV_WINDOW_DAYS, min_periods=tca_cfg.TCA_ADV_WINDOW_DAYS).mean()
    sigma = close.pct_change().rolling(tca_cfg.TCA_VOL_WINDOW_DAYS, min_periods=tca_cfg.TCA_VOL_WINDOW_DAYS).std()
    equity = float(initial_capital)
    curve: list[float] = [equity]
    trades: list[TradeRecord] = []
    in_position = {symbol: False for symbol in symbols}
    entry_price = {symbol: 0.0 for symbol in symbols}
    entry_time: dict[str, pd.Timestamp | None] = {symbol: None for symbol in symbols}
    entry_idx = {symbol: 0 for symbol in symbols}
    notional = initial_capital / max(1, len(symbols))
    blocked_orders = {"limit_up_buy": 0, "limit_down_sell": 0, "t_plus_one_sell": 0}
    transaction_cost = 0.0
    # FA3-BT-2(公式科学性维修复车G ⑤·2026-07-11·案A′):成本改名义额直减 equity -= event.cost。
    # 原 equity *= 1-cost_rate 把「基于 notional=capital/N 的单笔费率」打在全额 equity 上 →
    # 成本高估 ≈N 倍(N=篮子股数·N=1 退化正确);直减后 equity/transaction_cost/TradeRecord 三账合一。
    # 边界:cost ≥ equity 钳 0 并计数(cost_clamped 落 execution·不静默)。
    cost_clamped = 0
    cost_events: list[dict[str, Any]] = []
    entry_cost = {symbol: 0.0 for symbol in symbols}

    for idx in range(1, len(dates)):
        # 口径=**简单复利**:equity 是真实 P&L,与风险模型对数收益不同用途、勿跨口径比。
        # FA3-BT-1(公式科学性维修复车F·2026-07-11):持仓收益优先 pct_chg(已证=复权日收益·P-8),
        # raw close 环比跨除权把断层算收益(除权假死叉·MDD 虚大);pct_chg 缺格回落 raw 环比(不臆造)。
        active_returns: list[float] = []
        for symbol in symbols:
            if not in_position[symbol]:
                continue
            pct_value = pct_chg[symbol].iloc[idx]
            if pd.notna(pct_value):
                active_returns.append(float(pct_value) / 100.0)
                continue
            prev_price = _float(close[symbol].iloc[idx - 1])
            price = _float(close[symbol].iloc[idx])
            if prev_price and price and prev_price > 0:
                active_returns.append(price / prev_price - 1.0)
        if active_returns:
            equity *= 1.0 + mean(active_returns)

        for symbol in symbols:
            price = _float(close[symbol].iloc[idx])
            if price is None or price <= 0:
                continue
            desired = bool((_float(signal[symbol].iloc[idx - 1]) or 0.0) > 0)
            timestamp = pd.Timestamp(dates[idx])
            if desired and not in_position[symbol]:
                if bool(limit_up[symbol].iloc[idx]):
                    blocked_orders["limit_up_buy"] += 1
                    continue
                event = _cost_event(
                    timestamp=timestamp,
                    side="buy",
                    notional=notional,
                    price=price,
                    high=high,
                    low=low,
                    adv=adv,
                    sigma=sigma,
                    symbol=symbol,
                    mode=cost_mode,
                )
                cost_events.append(event)
                cost_amount = float(event.get("cost") or 0.0)
                if cost_amount >= equity:
                    cost_clamped += 1
                    equity = 0.0
                else:
                    equity -= cost_amount
                transaction_cost += cost_amount
                in_position[symbol] = True
                entry_cost[symbol] = float(event.get("cost") or 0.0)
                entry_price[symbol] = float(price) * (1.0 + float(event.get("price_adjustment_rate") or 0.0))
                entry_time[symbol] = timestamp
                entry_idx[symbol] = idx
            elif not desired and in_position[symbol] and entry_time[symbol] is not None:
                if idx <= entry_idx[symbol]:
                    blocked_orders["t_plus_one_sell"] += 1
                    continue
                if bool(limit_down[symbol].iloc[idx]):
                    blocked_orders["limit_down_sell"] += 1
                    continue
                event = _cost_event(
                    timestamp=timestamp,
                    side="sell",
                    notional=notional,
                    price=price,
                    high=high,
                    low=low,
                    adv=adv,
                    sigma=sigma,
                    symbol=symbol,
                    mode=cost_mode,
                )
                cost_events.append(event)
                cost_amount = float(event.get("cost") or 0.0)
                if cost_amount >= equity:
                    cost_clamped += 1
                    equity = 0.0
                else:
                    equity -= cost_amount
                transaction_cost += cost_amount
                trades.append(
                    _close_trade(
                        symbol,
                        entry_price[symbol],
                        float(price) * (1.0 - float(event.get("price_adjustment_rate") or 0.0)),
                        entry_time[symbol],
                        timestamp,
                        idx - entry_idx[symbol],
                        notional,
                        "signal",
                        commission=entry_cost[symbol] + float(event.get("cost") or 0.0),
                    )
                )
                in_position[symbol] = False
                entry_time[symbol] = None
        curve.append(equity)

    for symbol in symbols:
        if not in_position[symbol] or entry_time[symbol] is None:
            continue
        # end_of_backtest 只能在最后一个全局回测 bar 平仓；末 bar 无法成交时
        # 保持 open，禁止回溯较早价格伪造已知结束日的历史成交。
        last_idx = len(dates) - 1
        if last_idx <= entry_idx[symbol]:
            blocked_orders["t_plus_one_sell"] += 1
            continue
        last_price = _float(close[symbol].iloc[last_idx])
        if last_price is None or last_price <= 0:
            continue
        last_time = pd.Timestamp(dates[last_idx])
        limit_flag = limit_down[symbol].iloc[last_idx]
        if pd.isna(limit_flag):
            continue  # 无法证明非跌停，保持 open
        if bool(limit_flag):
            blocked_orders["limit_down_sell"] += 1
            continue
        event = _cost_event(
            timestamp=last_time,
            side="sell",
            notional=notional,
            price=last_price,
            high=high,
            low=low,
            adv=adv,
            sigma=sigma,
            symbol=symbol,
            mode=cost_mode,
        )
        cost_events.append(event)
        cost_amount = float(event.get("cost") or 0.0)
        if cost_amount >= equity:
            cost_clamped += 1
            equity = 0.0
        else:
            equity -= cost_amount
        transaction_cost += cost_amount
        curve[-1] = equity
        trades.append(
            _close_trade(
                symbol,
                entry_price[symbol],
                last_price * (1.0 - float(event.get("price_adjustment_rate") or 0.0)),
                entry_time[symbol],
                last_time,
                int(last_idx) - entry_idx[symbol],
                notional,
                "end_of_backtest",
                commission=entry_cost[symbol] + float(event.get("cost") or 0.0),
            )
        )

    execution = {
        **_execution_assumptions(),
        "blocked_orders": blocked_orders,
        "transaction_cost": round(transaction_cost, 6),
        "cost_clamped": cost_clamped,
        "cost_breakdown": summarize_cost_events(cost_events),
    }
    return pd.Series(curve, index=dates), trades, execution


def _aligned_frame(frame: pd.DataFrame | None, *, index: pd.Index, columns: list[str]) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame(index=index, columns=columns, dtype=float)
    return frame.reindex(index=index, columns=columns)


def _cost_event(
    *,
    timestamp: pd.Timestamp,
    side: str,
    notional: float,
    price: float,
    high: pd.DataFrame,
    low: pd.DataFrame,
    adv: pd.DataFrame,
    sigma: pd.DataFrame,
    symbol: str,
    mode: str | None,
) -> dict[str, Any]:
    return backtest_trade_cost(
        as_of=timestamp.date(),
        side=side,
        notional=notional,
        price=price,
        high=_cell(high, timestamp, symbol),
        low=_cell(low, timestamp, symbol),
        adv_notional=_cell(adv, timestamp, symbol),
        sigma=_cell(sigma, timestamp, symbol),
        mode=mode,
        legacy_commission_rate=COMMISSION_RATE,
        legacy_slippage_rate=SLIPPAGE_RATE,
    )


def _cell(frame: pd.DataFrame, timestamp: pd.Timestamp, symbol: str) -> float | None:
    if frame.empty or timestamp not in frame.index or symbol not in frame.columns:
        return None
    return _float(frame.at[timestamp, symbol])


def _close_trade(
    symbol: str,
    entry_price: float,
    exit_price: float,
    entry_time: pd.Timestamp,
    exit_time: pd.Timestamp,
    holding_bars: int,
    notional: float,
    exit_reason: str,
    commission: float = 0.0,
) -> TradeRecord:
    size = notional / entry_price if entry_price > 0 else 0.0
    pnl = (exit_price - entry_price) * size
    pnl_pct = (exit_price / entry_price - 1.0) if entry_price > 0 else 0.0
    return TradeRecord(
        symbol=str(symbol),
        direction=1,
        entry_price=entry_price,
        exit_price=exit_price,
        entry_time=entry_time,
        exit_time=exit_time,
        size=size,
        leverage=1.0,
        pnl=float(pnl),
        pnl_pct=float(pnl_pct),
        exit_reason=exit_reason,
        holding_bars=max(0, int(holding_bars)),
        commission=float(commission),
    )


def _summary(equity: pd.Series, trades: list[TradeRecord]) -> dict[str, Any]:
    returns = equity.pct_change().dropna().to_list()
    total_return = float(equity.iloc[-1] / equity.iloc[0] - 1.0) if equity.iloc[0] else 0.0
    annual_return = float((1.0 + total_return) ** (252 / max(1, len(equity))) - 1.0)
    peak = equity.cummax()
    drawdown = equity / peak.replace(0, np.nan) - 1.0
    max_drawdown = float(drawdown.min()) if not drawdown.empty else 0.0
    sharpe = 0.0
    if len(returns) > 1 and pstdev(returns) > 1e-12:
        sharpe = float(mean(returns) / pstdev(returns) * sqrt(252))
    downside = [value for value in returns if value < 0]
    sortino = 0.0
    if len(downside) > 1 and pstdev(downside) > 1e-12:
        sortino = float(mean(returns) / pstdev(downside) * sqrt(252))
    calmar = annual_return / abs(max_drawdown) if max_drawdown < 0 else None
    wins = sum(1 for trade in trades if trade_net_pnl(trade) > 0)
    return {
        "total_return": total_return,
        "annual_return": annual_return,
        "max_drawdown": max_drawdown,
        "sharpe": sharpe,
        "sortino": sortino,
        "calmar": calmar,
        "trades": len(trades),
        "trade_count": len(trades),
        "wins": wins,
        "win_rate": wins / len(trades) if trades else 0.0,
        "final_equity": float(equity.iloc[-1]),
        "final_value": float(equity.iloc[-1]),
    }


def _persist_backtest_result(result: dict[str, Any]) -> dict[str, Any]:
    ingest_batch_id = f"backtest:{result.get('strategy')}:{result.get('run_id')}"
    return _ANALYTICS_STORE.insert_backtest_result(result, ingest_batch_id=ingest_batch_id)


def _backtest_payload(payload: dict[str, Any]) -> dict[str, Any]:
    strategy = str(payload.get("strategy") or "ma_cross_long_only").strip().lower()
    if strategy != "ma_cross_long_only":
        raise ValueError("unsupported backtest strategy: only ma_cross_long_only is enabled for A-share scope")
    ts_codes = _normalize_codes(payload.get("ts_codes"))
    if not ts_codes:
        ts_code = str(payload.get("ts_code") or "").strip()
        ts_codes = _normalize_codes([ts_code] if ts_code else [])
    if not ts_codes:
        raise ValueError("ts_codes is required")
    # BE-024 ②(2026-07-17·回炉终态):默认 end = min(日历已收盘日, 行情实际最新入库日)——
    # 日历日 ≠ 行情已入库日(PREMARKET-DATE 教训的精细版):日历说今日是交易日但行情尚未
    # 入库到今日(如日历 07-17 vs 行情 07-16)→ 单取日历日 end 仍落在无数据日、tradable
    # 全判无可交易。缺一取另一(诚实降级)、全缺回退 today(原行为);start 同源 end-365;
    # 用户显式传日期零变。沿革:首版单取 latest_closed_trade_date·回炉补行情日 min。
    end = _date_value(payload.get("end_date"))
    if end is None:
        from src.services.data_sync.data_freshness import latest_closed_trade_date, latest_table_date

        calendar_end = latest_closed_trade_date()
        quote_end = latest_table_date("ts_daily_quotes", "trade_date")
        candidates = [d for d in (calendar_end, quote_end) if d is not None]
        end = min(candidates) if candidates else date.today()
    start = _date_value(payload.get("start_date")) or end - timedelta(days=365)
    if start > end:
        start, end = end, start
    params = dict(payload.get("params") or {})
    fast = max(2, min(int(params.get("fast") or payload.get("fast") or 5), 120))
    slow = max(3, min(int(params.get("slow") or payload.get("slow") or 20), 260))
    if fast >= slow:
        raise ValueError("fast must be smaller than slow")
    seed = int(payload.get("seed") if payload.get("seed") is not None else DEFAULT_SEED)
    validation = _validation_config(payload.get("validation"), seed=seed)
    return {
        "strategy": strategy,
        "ts_codes": ts_codes,
        "start_date": start,
        "end_date": end,
        "params": {"fast": fast, "slow": slow},
        "initial_capital": max(1000.0, float(payload.get("initial_capital") or 1_000_000.0)),
        "seed": seed,
        "validation": validation,
        "max_symbols": max(1, min(int(payload.get("max_symbols") or len(ts_codes)), 200)),
    }


def _validation_config(value: Any, *, seed: int) -> dict[str, Any]:
    raw = dict(value or {})
    return {
        "monte_carlo": {
            "n_simulations": max(50, min(int((raw.get("monte_carlo") or {}).get("n_simulations") or 500), 10000)),
            "seed": seed,
        },
        "bootstrap": {
            "n_bootstrap": max(50, min(int((raw.get("bootstrap") or {}).get("n_bootstrap") or 500), 10000)),
            "confidence": max(0.8, min(float((raw.get("bootstrap") or {}).get("confidence") or 0.95), 0.99)),
            "seed": seed,
        },
        "walk_forward": {
            "n_windows": max(2, min(int((raw.get("walk_forward") or {}).get("n_windows") or 5), 20)),
        },
    }


def _run_id(request: dict[str, Any], summary: dict[str, Any]) -> str:
    seed = {
        "query_version": BACKTEST_QUERY_VERSION,
        "request": request,
        "summary": {
            "start_date": summary.get("start_date"),
            "end_date": summary.get("end_date"),
            "samples": summary.get("samples"),
            "final_equity": summary.get("final_equity"),
        },
    }
    return hashlib.sha256(json.dumps(seed, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:32]


def _trade_to_dict(trade: TradeRecord) -> dict[str, Any]:
    return {
        "symbol": trade.symbol,
        "direction": trade.direction,
        "entry_price": trade.entry_price,
        "exit_price": trade.exit_price,
        "entry_time": trade.entry_time.isoformat(),
        "exit_time": trade.exit_time.isoformat(),
        "size": trade.size,
        "pnl": trade.pnl,
        "pnl_pct": trade.pnl_pct,
        "exit_reason": trade.exit_reason,
        "holding_bars": trade.holding_bars,
        "commission": trade.commission,
    }


def _normalize_codes(values: Any) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values or []:
        code = str(value or "").strip().upper()
        if code and code not in seen:
            seen.add(code)
            out.append(code)
    return out


def _contract_validation_fields(validation: dict[str, Any]) -> dict[str, Any]:
    monte_carlo = validation.get("monte_carlo") or {}
    bootstrap = validation.get("bootstrap") or {}
    walk_forward = validation.get("walk_forward") or {}
    windows = []
    for item in walk_forward.get("windows") or []:
        current = dict(item)
        if "idx" not in current:
            current["idx"] = current.get("window")
        windows.append(current)
    return {
        "monte_carlo": {
            **monte_carlo,
            "p_value": monte_carlo.get("p_value_sharpe"),
            "n_sim": monte_carlo.get("n_simulations"),
        },
        "bootstrap_sharpe_ci": {
            **bootstrap,
            "lo": bootstrap.get("ci_lower"),
            "hi": bootstrap.get("ci_upper"),
            "lower": bootstrap.get("ci_lower"),
            "upper": bootstrap.get("ci_upper"),
            "confidence": bootstrap.get("confidence"),
        },
        "walk_forward": {
            **walk_forward,
            "windows": windows,
            "consistency": walk_forward.get("consistency_rate"),
        },
    }


def _json_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def _float(value: Any) -> float | None:
    if value is None or pd.isna(value):
        return None
    return float(value)
