"""factor_science_prep_service 拆分 · market_load(GOD-FILE-SPLIT-001 B3 纯移零逻辑改)。"""
from __future__ import annotations

import csv
import ast
import importlib
import inspect
import json
import math
import multiprocessing
import resource
import time
import tracemalloc
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import numpy as np
from sqlalchemy import text

from src.config import factor_anchors as anchors
from src.config import risk_model_config as risk_cfg
from src.infrastructure.postgres import dispose_engine, fetch_all, session_scope
from src.quant.data_adapter import forward_return
from src.quant.factor_evaluation import evaluate_factor_panel
from src.quant.factor_science_prep import (
    factor_batches,
    monthly_non_overlapping_dates,
    non_overlapping_t_stat,
    series_distribution,
    top_quintile_turnover,
)
from src.quant.factors import evaluate_factor, get_factor, list_factors
from src.quant.factors.registry import FactorDefinition
from src.repositories import risk_model_repository
from src.services.data_sync.data_sync_unit_service import (
    claim_sync_units,
    heartbeat_units,
    mark_unit_failed,
    mark_unit_ok,
    prepare_sync_units,
    unit_status_counts,
)
from src.services.factor import factor_service as factor_mod
from src.services.data_sync.task_run_service import (
    create_task_run,
    mark_task_failed,
    mark_task_running,
    mark_task_succeeded,
    update_task_progress,
)
from src.services.market.tradable_universe_service import TRADABLE_ADV_WINDOW_DAYS, evaluate_tradable_status
from src.utils.dates import flexible_date_value
from src.utils.market_units import vwap_from_amount_vol


from src.services.factor.factor_science_prep_parts._shared import *  # noqa: F401,F403


def _load_market_panel_rows(*, start_date: date, end_date: date, ts_codes: list[str]) -> list[dict[str, Any]]:
    if not ts_codes:
        return []
    return _fetch_market_chunk(start_date, end_date, ts_codes)


def _load_market_panel_bundle(
    *,
    start_date: date,
    end_date: date,
    ts_codes: list[str],
    trade_dates: list[date] | None = None,
) -> tuple[dict[str, pd.DataFrame], dict[tuple[date, str], dict[str, Any]], int]:
    if not ts_codes:
        return {}, {}, 0
    ordered_codes = [str(code).upper() for code in ts_codes]
    ordered_dates = sorted([day for day in (trade_dates or []) if start_date <= day <= end_date])
    if not ordered_dates:
        ordered_dates = risk_model_repository.open_trade_dates(start_date=start_date, end_date=end_date)
    date_index = {day: idx for idx, day in enumerate(ordered_dates)}
    code_index = {code: idx for idx, code in enumerate(ordered_codes)}
    shape = (len(ordered_dates), len(ordered_codes))
    arrays = {
        column: np.full(shape, np.nan, dtype=np.float64)
        for column in ("open", "high", "low", "close", "volume", "amount", "vwap", "vwap_adjustment_ratio")
    }
    observed_date_indices: set[int] = set()
    rows_fetched = 0
    with session_scope() as session:
        session.execute(text("SET LOCAL max_parallel_workers_per_gather = 0"))
        rows = session.execute(
            text(
                """
                SELECT q.ts_code,
                       q.trade_date,
                       q.open::double precision * a.adj_factor::double precision AS open,
                       q.high::double precision * a.adj_factor::double precision AS high,
                       q.low::double precision * a.adj_factor::double precision AS low,
                       q.close::double precision * a.adj_factor::double precision AS close,
                       q.vol::double precision AS volume,
                       q.amount::double precision AS amount,
                       a.adj_factor::double precision AS adj_factor
                FROM ts_daily_quotes q
                JOIN ts_adj_factors a ON a.ts_code = q.ts_code
                                     AND a.trade_date = q.trade_date
                                     AND a.adj_factor > 0
                WHERE q.trade_date BETWEEN :start_date AND :end_date
                  AND q.ts_code = ANY(:ts_codes)
                  AND q.close > 0
                ORDER BY q.trade_date, q.ts_code
                """
            ),
            {"start_date": start_date, "end_date": end_date, "ts_codes": ts_codes},
        ).mappings()
        for row in rows:
            code = str(row["ts_code"]).upper()
            trade_date = flexible_date_value(row.get("trade_date"))
            if trade_date is None or trade_date not in date_index or code not in code_index:
                continue
            row_idx = date_index[trade_date]
            col_idx = code_index[code]
            observed_date_indices.add(row_idx)
            for column in ("open", "high", "low", "close", "volume", "amount"):
                value = row.get(column)
                if _finite(value):
                    arrays[column][row_idx, col_idx] = float(value)
            raw_vwap = vwap_from_amount_vol(row.get("amount"), row.get("volume"), market="equity_cn")
            if raw_vwap is not None and _finite(row.get("adj_factor")):
                adjustment_ratio = float(row["adj_factor"])
                arrays["vwap_adjustment_ratio"][row_idx, col_idx] = adjustment_ratio
                arrays["vwap"][row_idx, col_idx] = raw_vwap * adjustment_ratio
            rows_fetched += 1
    if rows_fetched <= 0:
        return {}, {}, 0
    kept_indices = sorted(observed_date_indices)
    kept_dates = [ordered_dates[idx] for idx in kept_indices]
    panel: dict[str, pd.DataFrame] = {}
    index = pd.Index(kept_dates, name="trade_date")
    columns = pd.Index(ordered_codes, name="ts_code")
    for column, values in arrays.items():
        panel[column] = pd.DataFrame(values[kept_indices, :], index=index, columns=columns, copy=False)
    # 死链清理(RETURN-CONVENTION-UNIFY):曾 panel["returns"]=close.pct_change(),下游从不读
    # (base["returns"] 来自 forward_return 现算)——删除,不再算无谓简单收益。
    return panel, {}, rows_fetched


def _fetch_market_chunk(start_date: date, end_date: date, ts_codes: list[str]) -> list[dict[str, Any]]:
    with session_scope() as session:
        session.execute(text("SET LOCAL max_parallel_workers_per_gather = 0"))
        params = {"start_date": start_date, "end_date": end_date, "ts_codes": ts_codes}
        quotes = session.execute(
            text(
                """
                SELECT ts_code, trade_date,
                       open::double precision AS open,
                       high::double precision AS high,
                       low::double precision AS low,
                       close::double precision AS close,
                       vol::double precision AS volume,
                       amount::double precision AS amount
                FROM ts_daily_quotes
                WHERE trade_date BETWEEN :start_date AND :end_date
                  AND ts_code = ANY(:ts_codes)
                  AND close > 0
                ORDER BY trade_date, ts_code
                """
            ),
            params,
        ).mappings().all()
        adj = {
            (row["trade_date"], str(row["ts_code"]).upper()): float(row["adj_factor"])
            for row in session.execute(
                text(
                    """
                    SELECT ts_code, trade_date, adj_factor::double precision AS adj_factor
                    FROM ts_adj_factors
                    WHERE trade_date BETWEEN :start_date AND :end_date
                      AND ts_code = ANY(:ts_codes)
                      AND adj_factor > 0
                    """
                ),
                params,
            ).mappings()
            if row.get("adj_factor") is not None
        }
        metadata = {
            str(row["ts_code"]).upper(): row.get("industry")
            for row in session.execute(
                text(
                    """
                    SELECT ts_code, COALESCE(sw_industry_l1, industry) AS industry
                    FROM stock_metadata
                    WHERE ts_code = ANY(:ts_codes)
                    """
                ),
                {"ts_codes": ts_codes},
            ).mappings()
        }
    out: list[dict[str, Any]] = []
    for row in quotes:
        trade_date = row["trade_date"]
        code = str(row["ts_code"]).upper()
        factor = adj.get((trade_date, code))
        if factor is None or factor <= 0:
            continue
        volume = row.get("volume")
        amount = row.get("amount")
        out.append(
            {
                "ts_code": code,
                "trade_date": trade_date,
                "open": _mul(row.get("open"), factor),
                "high": _mul(row.get("high"), factor),
                "low": _mul(row.get("low"), factor),
                "close": _mul(row.get("close"), factor),
                "volume": volume,
                "amount": amount,
                "vwap_adjustment_ratio": factor,
                "vwap": _mul(vwap_from_amount_vol(amount, volume, market="equity_cn"), factor),
                "turnover_rate": None,
                "pe_ttm": None,
                "pb": None,
                "ps_ttm": None,
                "total_mv": None,
                "industry": metadata.get(code),
            }
        )
    return out


def _date_chunks(start_date: date, end_date: date, *, days: int) -> list[tuple[date, date]]:
    chunks: list[tuple[date, date]] = []
    current = start_date
    step = timedelta(days=max(int(days), 1))
    while current <= end_date:
        chunk_end = min(end_date, current + step - timedelta(days=1))
        chunks.append((current, chunk_end))
        current = chunk_end + timedelta(days=1)
    return chunks


def _market_metadata(rows: list[dict[str, Any]]) -> dict[tuple[date, str], dict[str, Any]]:
    out: dict[tuple[date, str], dict[str, Any]] = {}
    for row in rows:
        trade_date = flexible_date_value(row.get("trade_date"))
        code = str(row.get("ts_code") or "").upper()
        if trade_date is None or not code:
            continue
        out[(trade_date, code)] = {"total_mv": row.get("total_mv"), "industry": row.get("industry")}
    return out


def _daily_basic_metadata(eval_dates: list[date], ts_codes: list[str]) -> dict[tuple[date, str], dict[str, Any]]:
    out: dict[tuple[date, str], dict[str, Any]] = {}
    if not eval_dates or not ts_codes:
        return out
    metadata = _stock_industry_map(ts_codes)
    rows = fetch_all(
        """
        SELECT ts_code,
               trade_date,
               total_mv::double precision AS total_mv,
               turnover_rate::double precision AS turnover_rate,
               volume_ratio::double precision AS volume_ratio,
               pe_ttm::double precision AS pe_ttm,
               pb::double precision AS pb,
               ps_ttm::double precision AS ps_ttm
        FROM ts_daily_basic
        WHERE trade_date = ANY(:eval_dates)
          AND ts_code = ANY(:ts_codes)
          AND total_mv IS NOT NULL
          AND total_mv > 0
        """,
        {"eval_dates": eval_dates, "ts_codes": ts_codes},
    )
    for row in rows:
        trade_date = flexible_date_value(row.get("trade_date"))
        code = str(row.get("ts_code") or "").upper()
        if trade_date is None or not code:
            continue
        out[(trade_date, code)] = {
            "total_mv": row.get("total_mv"),
            "turnover_rate": row.get("turnover_rate"),
            "volume_ratio": row.get("volume_ratio"),
            "pe_ttm": row.get("pe_ttm"),
            "pb": row.get("pb"),
            "ps_ttm": row.get("ps_ttm"),
            "industry": metadata.get(code),
        }
    return out


def _stock_industry_map(ts_codes: list[str]) -> dict[str, Any]:
    rows = fetch_all(
        """
        SELECT ts_code, COALESCE(sw_industry_l1, industry) AS industry
        FROM stock_metadata
        WHERE ts_code = ANY(:ts_codes)
        """,
        {"ts_codes": ts_codes},
    )
    return {str(row["ts_code"]).upper(): row.get("industry") for row in rows if row.get("ts_code")}


def _risk_exposure_map(eval_dates: list[date], ts_codes: list[str]) -> dict[tuple[date, str], dict[str, float]]:
    rows = risk_model_repository.factor_exposures_for_dates(
        dates=eval_dates,
        ts_codes=ts_codes,
        factors=list(STYLE_FACTORS),
    )
    out: dict[tuple[date, str], dict[str, float]] = {}
    for row in rows:
        trade_date = flexible_date_value(row.get("trade_date"))
        code = str(row.get("ts_code") or "").upper()
        factor = str(row.get("factor") or "")
        value = row.get("value")
        if trade_date is None or not code or factor not in STYLE_FACTORS or value is None:
            continue
        out.setdefault((trade_date, code), {})[factor] = float(value)
    return out


def _build_eval_bases_by_horizon(
    *,
    panel: dict[str, pd.DataFrame],
    meta: dict[tuple[date, str], dict[str, Any]],
    exposures: dict[tuple[date, str], dict[str, float]],
    eval_dates: list[date],
    horizons: tuple[int, ...],
    tradable_by_date: dict[date, set[str]],
) -> dict[int, dict[date, dict[str, Any]]]:
    close = panel.get("close", pd.DataFrame())
    if close.empty:
        return {int(horizon): {} for horizon in horizons}
    close_columns = list(close.columns)
    out: dict[int, dict[date, dict[str, Any]]] = {}
    for horizon in horizons:
        parsed_horizon = max(int(horizon), 1)
        fwd_returns = forward_return(close, parsed_horizon)  # 简单前瞻收益·IC 标签(rank_ic 口径无关)
        by_date: dict[date, dict[str, Any]] = {}
        for trade_date in eval_dates:
            if trade_date not in fwd_returns.index:
                continue
            by_date[trade_date] = _shared_evaluation_base(
                trade_date=trade_date,
                close_columns=close_columns,
                returns=fwd_returns.loc[trade_date],
                meta=meta,
                exposures=exposures,
                tradable=tradable_by_date.get(trade_date, set()),
            )
        out[parsed_horizon] = by_date
    return out


def _composite_factor_frames(
    *,
    panel: dict[str, pd.DataFrame],
    meta: dict[tuple[date, str], dict[str, Any]],
    eval_dates: list[date],
    ts_codes: list[str],
) -> dict[str, pd.DataFrame]:
    close = panel.get("close", pd.DataFrame())
    momentum = _momentum_scores(close, eval_dates=eval_dates, ts_codes=ts_codes)
    values_by_factor: dict[str, list[list[float | None]]] = {key: [] for key in COMPOSITE_FACTOR_IDS}
    fundamental_cache: dict[tuple[Any, ...], dict[str, dict[str, float | None]]] = {}
    for trade_date in eval_dates:
        event_scores = _event_scores(trade_date, ts_codes)
        vintage_key = _fundamental_vintage_key(trade_date)
        if vintage_key not in fundamental_cache:
            fundamental_cache[vintage_key] = _fundamental_scores(trade_date, ts_codes)
        fundamentals = fundamental_cache[vintage_key]
        day_values: dict[str, list[float | None]] = {key: [] for key in COMPOSITE_FACTOR_IDS}
        for code in ts_codes:
            metadata = meta.get((trade_date, code), {})
            valuation = _valuation_score(metadata)
            liquidity = _liquidity_score(metadata)
            momentum_value = momentum.get((trade_date, code))
            event_value = event_scores.get(code, anchors.EVENT_NEUTRAL_SCORE)
            dividend_value = anchors.DIVIDEND_ADJUSTED_SCORE if code in close.columns and trade_date in close.index and _finite(close.at[trade_date, code]) else None
            day_values["valuation"].append(valuation)
            day_values["liquidity"].append(liquidity)
            day_values["momentum"].append(momentum_value)
            day_values["event"].append(event_value)
            day_values["dividend_adjustment"].append(dividend_value)
            for key in ("quality", "growth", "leverage"):
                day_values[key].append(fundamentals.get(code, {}).get(key))
        for code in ts_codes:
            idx = len(day_values["data_quality"])
            present = sum(
                1
                for key in (
                    "valuation",
                    "quality",
                    "growth",
                    "leverage",
                    "momentum",
                    "liquidity",
                    "event",
                    "dividend_adjustment",
                )
                if _finite(day_values[key][idx])
            )
            missing = 8 - present
            day_values["data_quality"].append(factor_mod._clamp(anchors.DATA_QUALITY_BASE_SCORE - missing * anchors.DATA_QUALITY_MISSING_PENALTY))
        for key in COMPOSITE_FACTOR_IDS:
            values_by_factor[key].append(day_values[key])
    return {
        key: pd.DataFrame(values, index=pd.Index(eval_dates), columns=ts_codes, dtype=float)
        for key, values in values_by_factor.items()
    }


def _valuation_score(metadata: dict[str, Any]) -> float | None:
    return factor_mod._mean_present(
        [
            factor_mod._score_lower_better(factor_mod._to_float(metadata.get("pe_ttm")), best=anchors.VALUATION_PE_TTM.best, worst=anchors.VALUATION_PE_TTM.worst),
            factor_mod._score_lower_better(factor_mod._to_float(metadata.get("pb")), best=anchors.VALUATION_PB.best, worst=anchors.VALUATION_PB.worst),
            factor_mod._score_lower_better(factor_mod._to_float(metadata.get("ps_ttm")), best=anchors.VALUATION_PS_TTM.best, worst=anchors.VALUATION_PS_TTM.worst),
        ]
    )


def _liquidity_score(metadata: dict[str, Any]) -> float | None:
    return factor_mod._mean_present(
        [
            factor_mod._score_band(
                factor_mod._to_float(metadata.get("turnover_rate")),
                low=anchors.LIQUIDITY_TURNOVER_RATE.low,
                high=anchors.LIQUIDITY_TURNOVER_RATE.high,
                ideal_low=anchors.LIQUIDITY_TURNOVER_RATE.ideal_low,
                ideal_high=anchors.LIQUIDITY_TURNOVER_RATE.ideal_high,
            ),
            factor_mod._score_band(
                factor_mod._to_float(metadata.get("volume_ratio")),
                low=anchors.LIQUIDITY_VOLUME_RATIO.low,
                high=anchors.LIQUIDITY_VOLUME_RATIO.high,
                ideal_low=anchors.LIQUIDITY_VOLUME_RATIO.ideal_low,
                ideal_high=anchors.LIQUIDITY_VOLUME_RATIO.ideal_high,
            ),
        ]
    )


def _momentum_scores(close: pd.DataFrame, *, eval_dates: list[date], ts_codes: list[str]) -> dict[tuple[date, str], float | None]:
    if close.empty:
        return {}
    ret20 = close / close.shift(20) - 1.0
    ret60 = close / close.shift(60) - 1.0
    ma20 = close.rolling(20, min_periods=20).mean()
    ma60 = close.rolling(60, min_periods=60).mean()
    high60 = close.rolling(60, min_periods=20).max()
    out: dict[tuple[date, str], float | None] = {}
    for trade_date in eval_dates:
        if trade_date not in close.index:
            continue
        for code in ts_codes:
            latest = _frame_value(close, trade_date, code)
            ma20_value = _frame_value(ma20, trade_date, code)
            ma60_value = _frame_value(ma60, trade_date, code)
            high60_value = _frame_value(high60, trade_date, code)
            close_to_ma20 = factor_mod._pct_change(latest, ma20_value)
            ma20_to_ma60 = factor_mod._pct_change(ma20_value, ma60_value)
            drawdown = factor_mod._pct_change(latest, high60_value)
            out[(trade_date, code)] = factor_mod._mean_present(
                [
                    factor_mod._score_band(_as_pct(_frame_value(ret20, trade_date, code)), low=anchors.MOMENTUM_RET_20D.low, high=anchors.MOMENTUM_RET_20D.high, ideal_low=anchors.MOMENTUM_RET_20D.ideal_low, ideal_high=anchors.MOMENTUM_RET_20D.ideal_high),
                    factor_mod._score_band(_as_pct(_frame_value(ret60, trade_date, code)), low=anchors.MOMENTUM_RET_60D.low, high=anchors.MOMENTUM_RET_60D.high, ideal_low=anchors.MOMENTUM_RET_60D.ideal_low, ideal_high=anchors.MOMENTUM_RET_60D.ideal_high),
                    factor_mod._score_higher_better(close_to_ma20, best=anchors.MOMENTUM_CLOSE_TO_MA20.best, worst=anchors.MOMENTUM_CLOSE_TO_MA20.worst),
                    factor_mod._score_higher_better(ma20_to_ma60, best=anchors.MOMENTUM_MA20_TO_MA60.best, worst=anchors.MOMENTUM_MA20_TO_MA60.worst),
                    factor_mod._score_higher_better(drawdown, best=anchors.MOMENTUM_DRAWDOWN_60D.best, worst=anchors.MOMENTUM_DRAWDOWN_60D.worst),
                ]
            )
    return out


__all__ = [
    "_load_market_panel_rows",
    "_load_market_panel_bundle",
    "_fetch_market_chunk",
    "_date_chunks",
    "_market_metadata",
    "_daily_basic_metadata",
    "_stock_industry_map",
    "_risk_exposure_map",
    "_build_eval_bases_by_horizon",
    "_composite_factor_frames",
    "_momentum_scores",
    "_valuation_score",
    "_liquidity_score",
]

# ── 底部 sibling 交叉 import(破环:各 part defs 全在前) ──
from src.services.factor.factor_science_prep_parts.compute import _shared_evaluation_base  # noqa: E402
from src.services.factor.factor_science_prep_parts.financial import _event_scores, _fundamental_scores, _fundamental_vintage_key  # noqa: E402
