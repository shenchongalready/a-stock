"""factor_science_prep_service 拆分 · compute(GOD-FILE-SPLIT-001 B3 纯移零逻辑改)。"""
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


from src.services.factor.factor_science_prep_parts._shared import *  # noqa: F401,F403


def _factor_operator_names(candidate: PrepCandidate) -> list[str]:
    if candidate.definition is None:
        return ["composite_dimension"]
    operators: set[str] = set()
    formula = str(candidate.definition.formula or "").strip()
    tree: ast.AST | None = None
    if formula and formula.lower() != "see body":
        try:
            tree = ast.parse(formula, mode="eval")
        except SyntaxError:
            tree = None
    if tree is None:
        tree = _factor_compute_ast(candidate.definition)
    if tree is None:
        return []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                operators.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                operators.add(node.func.attr)
    return sorted(operators)


def _factor_compute_ast(definition: FactorDefinition) -> ast.AST | None:
    try:
        module = importlib.import_module(definition.module_path)
        source = inspect.getsource(module.compute)
        return ast.parse(source)
    except (AttributeError, ImportError, OSError, TypeError, SyntaxError):
        return None


def _candidate_values(candidate: PrepCandidate, *, panel: dict[str, pd.DataFrame], composite_frames: dict[str, pd.DataFrame]) -> pd.DataFrame:
    if candidate.definition is not None:
        return evaluate_factor(candidate.definition, panel)
    return composite_frames.get(candidate.factor_id, pd.DataFrame())


def _evaluation_rows(
    factor_values: pd.DataFrame,
    *,
    panel: dict[str, pd.DataFrame],
    meta: dict[tuple[date, str], dict[str, Any]],
    exposures: dict[tuple[date, str], dict[str, float]],
    eval_dates: list[date],
    horizon: int,
    tradable_by_date: dict[date, set[str]],
) -> list[dict[str, Any]]:
    close = panel.get("close", pd.DataFrame())
    if factor_values.empty or close.empty:
        return []
    fwd_returns = forward_return(close, max(int(horizon), 1))  # 简单前瞻收益·IC 标签(rank_ic 口径无关)
    rows: list[dict[str, Any]] = []
    for trade_date in eval_dates:
        if trade_date not in factor_values.index or trade_date not in fwd_returns.index:
            continue
        values = factor_values.loc[trade_date].dropna()
        returns = fwd_returns.loc[trade_date].dropna()
        tradable = tradable_by_date.get(trade_date, set())
        for code in values.index.intersection(returns.index):
            ts_code = str(code).upper()
            if ts_code not in tradable:
                continue
            value = values.get(code)
            fwd_return = returns.get(code)
            if not _finite(value) or not _finite(fwd_return):
                continue
            metadata = meta.get((trade_date, ts_code), {})
            risk_exposures = exposures.get((trade_date, ts_code), {})
            if len(risk_exposures) != len(STYLE_FACTORS):
                continue
            rows.append(
                {
                    "trade_date": trade_date,
                    "ts_code": ts_code,
                    "factor_value": float(value),
                    "fwd_return": float(fwd_return),
                    "total_mv": metadata.get("total_mv"),
                    "industry": metadata.get("industry"),
                    "risk_exposures": risk_exposures,
                }
            )
    return rows


def _evaluate_candidates_batch(
    candidates: list[PrepCandidate],
    *,
    factor_values_by_id: dict[str, pd.DataFrame],
    panel: dict[str, pd.DataFrame],
    meta: dict[tuple[date, str], dict[str, Any]],
    exposures: dict[tuple[date, str], dict[str, float]],
    eval_dates: list[date],
    horizon: int,
    tradable_by_date: dict[date, set[str]],
    min_samples_per_date: int,
    eval_base_by_date: dict[date, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    close = panel.get("close", pd.DataFrame())
    if close.empty:
        return [_insufficient(candidate, horizon, "insufficient_rows", 0) for candidate in candidates]
    states: dict[str, dict[str, Any]] = {candidate.factor_id: _empty_eval_state(candidate, horizon) for candidate in candidates}
    factor_ids = [candidate.factor_id for candidate in candidates]

    for trade_date in eval_dates:
        base = (eval_base_by_date or {}).get(trade_date)
        if base is None:
            fwd_returns = forward_return(close, max(int(horizon), 1))  # 简单前瞻收益·IC 标签(rank_ic 口径无关)
            if trade_date not in fwd_returns.index:
                continue
            base = _shared_evaluation_base(
                trade_date=trade_date,
                close_columns=list(close.columns),
                returns=fwd_returns.loc[trade_date],
                meta=meta,
                exposures=exposures,
                tradable=tradable_by_date.get(trade_date, set()),
            )
        if len(base["codes"]) < min_samples_per_date:
            continue
        values_by_factor = _factor_values_for_date(factor_values_by_id, factor_ids=factor_ids, trade_date=trade_date, codes=base["codes"])
        _evaluate_date_batch(
            trade_date=trade_date,
            factor_ids=factor_ids,
            values_by_factor=values_by_factor,
            base=base,
            states=states,
            min_samples_per_date=min_samples_per_date,
        )

    return [_evidence_from_state(candidate, states[candidate.factor_id], horizon, min_samples_per_date) for candidate in candidates]


def _empty_eval_state(candidate: PrepCandidate, horizon: int) -> dict[str, Any]:
    return {
        "candidate": candidate,
        "horizon": horizon,
        "samples": 0,
        "daily": [],
        "rank_ics": [],
        "raw_rank_ics": [],
        "spreads": [],
        "top_returns": [],
        "bottom_returns": [],
        "quantile_history": [],
        "turnover_rows": [],
        "neutralized_samples": 0,
    }


def _shared_evaluation_base(
    *,
    trade_date: date,
    close_columns: list[Any],
    returns: pd.Series,
    meta: dict[tuple[date, str], dict[str, Any]],
    exposures: dict[tuple[date, str], dict[str, float]],
    tradable: set[str],
) -> dict[str, Any]:
    codes: list[str] = []
    fwd: list[float] = []
    weights: list[float] = []
    industries: list[str] = []
    risk_valid: list[bool] = []
    style_rows: list[dict[str, float]] = []
    for raw_code in close_columns:
        code = str(raw_code).upper()
        if code not in tradable:
            continue
        value = returns.get(raw_code)
        if not _finite(value):
            continue
        metadata = meta.get((trade_date, code), {})
        total_mv = factor_mod._to_float(metadata.get("total_mv"))
        industry = str(metadata.get("industry") or "").strip()
        risk_exposures = exposures.get((trade_date, code), {})
        if len(risk_exposures) != len(STYLE_FACTORS):
            continue
        complete_risk_row = total_mv is not None and total_mv > 0 and bool(industry) and len(risk_exposures) == len(STYLE_FACTORS)
        codes.append(code)
        fwd.append(float(value))
        weights.append(float(total_mv) if total_mv is not None else np.nan)
        industries.append(industry)
        risk_valid.append(complete_risk_row)
        style_rows.append({factor: float(risk_exposures[factor]) if factor in risk_exposures else np.nan for factor in STYLE_FACTORS})
    style_matrix = np.asarray([[row[factor] for factor in STYLE_FACTORS] for row in style_rows], dtype=np.float64) if style_rows else np.empty((0, len(STYLE_FACTORS)))
    return {
        "codes": codes,
        "returns": np.asarray(fwd, dtype=np.float64),
        "weights": np.asarray(weights, dtype=np.float64),
        "industries": industries,
        "risk_valid": np.asarray(risk_valid, dtype=bool),
        "style_matrix": style_matrix,
    }


def _factor_values_for_date(
    factor_values_by_id: dict[str, pd.DataFrame],
    *,
    factor_ids: list[str],
    trade_date: date,
    codes: list[str],
) -> dict[str, np.ndarray]:
    out: dict[str, np.ndarray] = {}
    for factor_id in factor_ids:
        frame = factor_values_by_id.get(factor_id, pd.DataFrame())
        values = np.full(len(codes), np.nan, dtype=np.float64)
        if frame.empty or trade_date not in frame.index:
            out[factor_id] = values
            continue
        row = frame.loc[trade_date]
        for idx, code in enumerate(codes):
            value = row.get(code)
            if _finite(value):
                values[idx] = float(value)
        out[factor_id] = values
    return out


def _evaluate_date_batch(
    *,
    trade_date: date,
    factor_ids: list[str],
    values_by_factor: dict[str, np.ndarray],
    base: dict[str, Any],
    states: dict[str, dict[str, Any]],
    min_samples_per_date: int,
) -> None:
    returns = base["returns"]
    grouped: dict[bytes, list[dict[str, Any]]] = {}
    for factor_id in factor_ids:
        values = values_by_factor[factor_id]
        mask = np.isfinite(values)
        sample_count = int(mask.sum())
        if sample_count < min_samples_per_date:
            states[factor_id]["samples"] += sample_count
            continue
        grouped.setdefault(mask.tobytes(), []).append({"factor_id": factor_id, "mask": mask, "sample_count": sample_count})

    for group in grouped.values():
        mask = group[0]["mask"]
        sample_count = int(group[0]["sample_count"])
        indices = np.flatnonzero(mask)
        codes = [base["codes"][idx] for idx in indices]
        group_returns = returns[indices]
        # excess=**截面去均值的简单前瞻收益**(IC/分层用),≠风险模型的对数超额 ret-market_ret;二者口径不同、勿混比。
        excess = group_returns - float(np.mean(group_returns))
        risk_positions = np.flatnonzero(base["risk_valid"][indices])
        industry_names = sorted({base["industries"][idx] for idx in indices if str(base["industries"][idx]).strip()})
        factor_count = 1 + len(industry_names) + len(STYLE_FACTORS)
        prepared: list[dict[str, Any]] = []
        for item in group:
            factor_id = str(item["factor_id"])
            values = values_by_factor[factor_id][indices]
            _append_turnover_rows(states[factor_id], trade_date=trade_date, codes=codes, values=values)
            zscores = factor_mod._winsorized_zscores([float(value) for value in values])
            if zscores is None:
                _append_daily(
                    states[factor_id],
                    trade_date=trade_date,
                    samples=sample_count,
                    raw_values=values,
                    raw_returns=group_returns,
                    neutralized_signal=np.asarray([], dtype=np.float64),
                    neutralized_excess_return=np.asarray([], dtype=np.float64),
                )
                continue
            prepared.append({"factor_id": factor_id, "values": values, "z": np.asarray(zscores, dtype=np.float64)})
        if not prepared:
            continue
        if len(risk_positions) <= factor_count:
            for item in prepared:
                _append_daily(
                    states[item["factor_id"]],
                    trade_date=trade_date,
                    samples=sample_count,
                    raw_values=item["values"],
                    raw_returns=group_returns,
                    neutralized_signal=np.asarray([], dtype=np.float64),
                    neutralized_excess_return=np.asarray([], dtype=np.float64),
                )
            continue
        risk_indices = indices[risk_positions]
        x = _design_matrix_for_indices(base, risk_indices, industry_names=industry_names)
        weights = base["weights"][risk_indices]
        if not np.isfinite(weights).all() or np.any(weights <= 0):
            for item in prepared:
                _append_daily(
                    states[item["factor_id"]],
                    trade_date=trade_date,
                    samples=sample_count,
                    raw_values=item["values"],
                    raw_returns=group_returns,
                    neutralized_signal=np.asarray([], dtype=np.float64),
                    neutralized_excess_return=np.asarray([], dtype=np.float64),
                )
            continue
        sqrt_weights = np.sqrt(weights)
        z_matrix = np.column_stack([item["z"][risk_positions] for item in prepared])
        try:
            beta, _, _, _ = np.linalg.lstsq(x * sqrt_weights[:, None], z_matrix * sqrt_weights[:, None], rcond=None)
        except ValueError:
            for item in prepared:
                _append_daily(
                    states[item["factor_id"]],
                    trade_date=trade_date,
                    samples=sample_count,
                    raw_values=item["values"],
                    raw_returns=group_returns,
                    neutralized_signal=np.asarray([], dtype=np.float64),
                    neutralized_excess_return=np.asarray([], dtype=np.float64),
                )
            continue
        residual_matrix = z_matrix - x @ beta
        for col, item in enumerate(prepared):
            _append_daily(
                states[item["factor_id"]],
                trade_date=trade_date,
                samples=sample_count,
                raw_values=item["values"],
                raw_returns=group_returns,
                neutralized_signal=residual_matrix[:, col],
                neutralized_excess_return=excess[risk_positions],
            )


def _append_empty_daily(state: dict[str, Any], *, trade_date: date, samples: int) -> None:
    if samples <= 0:
        return
    state["samples"] += samples
    state["daily"].append(
        {
            "trade_date": str(trade_date),
            "samples": samples,
            "neutralized_samples": 0,
            "ic": None,
            "rank_ic": None,
            "raw_ic": None,
            "raw_rank_ic": None,
            "top_return": None,
            "bottom_return": None,
            "spread": None,
            "quantile_returns": [],
        }
    )


def _append_turnover_rows(state: dict[str, Any], *, trade_date: date, codes: list[str], values: np.ndarray) -> None:
    for code, value in zip(codes, values):
        state["turnover_rows"].append({"trade_date": trade_date, "ts_code": code, "factor_value": float(value)})


def _design_matrix_for_indices(base: dict[str, Any], indices: np.ndarray, *, industry_names: list[str]) -> np.ndarray:
    industries = [base["industries"][idx] for idx in indices]
    x = np.zeros((len(indices), 1 + len(industry_names) + len(STYLE_FACTORS)), dtype=np.float64)
    if len(indices):
        x[:, 0] = 1.0
    industry_index = {industry: idx for idx, industry in enumerate(industry_names)}
    for row_idx, industry in enumerate(industries):
        x[row_idx, 1 + industry_index[industry]] = 1.0
    if len(indices):
        x[:, 1 + len(industry_names) :] = base["style_matrix"][indices, :]
    return x


def _append_daily(
    state: dict[str, Any],
    *,
    trade_date: date,
    samples: int,
    raw_values: np.ndarray,
    raw_returns: np.ndarray,
    neutralized_signal: np.ndarray,
    neutralized_excess_return: np.ndarray,
) -> None:
    state["samples"] += samples
    raw_signal = _raw_pearson_signal(raw_values)
    raw_ic = _stable_pearson(raw_signal, raw_returns) if raw_signal is not None else None
    raw_rank_ic = _stable_pearson(
        np.asarray(factor_mod._rank([float(v) for v in raw_values]), dtype=np.float64),
        np.asarray(factor_mod._rank([float(v) for v in raw_returns]), dtype=np.float64),
    )
    if raw_rank_ic is not None:
        state["raw_rank_ics"].append(raw_rank_ic)
    neutralized_samples = int(len(neutralized_signal))
    ic = None
    rank_ic = None
    top_mean = None
    bottom_mean = None
    spread = None
    quantile_means: list[float | None] = []
    if neutralized_samples:
        ic = _stable_pearson(neutralized_signal, neutralized_excess_return)
        rank_ic = _stable_pearson(
            np.asarray(factor_mod._rank([float(v) for v in neutralized_signal]), dtype=np.float64),
            np.asarray(factor_mod._rank([float(v) for v in neutralized_excess_return]), dtype=np.float64),
        )
        if rank_ic is not None:
            state["rank_ics"].append(rank_ic)
        ordered_idx = sorted(range(neutralized_samples), key=lambda idx: float(neutralized_signal[idx]), reverse=True)
        ordered_returns = [float(neutralized_excess_return[idx]) for idx in ordered_idx]
        quantile_means = _quantile_means_from_ordered_returns(ordered_returns, 5)
        state["quantile_history"].append(quantile_means)
        top_mean = quantile_means[0] if quantile_means else None
        bottom_mean = quantile_means[-1] if quantile_means else None
        spread = top_mean - bottom_mean if top_mean is not None and bottom_mean is not None else None
        if top_mean is not None:
            state["top_returns"].append(top_mean)
        if bottom_mean is not None:
            state["bottom_returns"].append(bottom_mean)
        if spread is not None:
            state["spreads"].append(spread)
        state["neutralized_samples"] += neutralized_samples
    state["daily"].append(
        {
            "trade_date": str(trade_date),
            "samples": samples,
            "neutralized_samples": neutralized_samples,
            "ic": factor_mod._round(ic, 6),
            "rank_ic": factor_mod._round(rank_ic, 6),
            "raw_ic": factor_mod._round(raw_ic, 6),
            "raw_rank_ic": factor_mod._round(raw_rank_ic, 6),
            "top_return": factor_mod._round(top_mean, 6),
            "bottom_return": factor_mod._round(bottom_mean, 6),
            "spread": factor_mod._round(spread, 6),
            "quantile_returns": [factor_mod._round(value, 6) for value in quantile_means],
        }
    )


def _raw_pearson_signal(values: np.ndarray) -> np.ndarray | None:
    """Raw Pearson diagnostic uses the same winsorized cross-section as neutralization.

    This is a diagnostic-only path. Rank IC admission metrics continue to use
    the neutralized signal path; this helper prevents extreme zoo values from
    overflowing a raw side-channel correlation.
    """
    zscores = _stable_winsorized_zscores(values)
    if zscores is None:
        return None
    return zscores


def _stable_winsorized_zscores(values: np.ndarray) -> np.ndarray | None:
    clean = np.asarray(values, dtype=np.float64)
    clean = clean[np.isfinite(clean)]
    if len(clean) < 2:
        return None
    low = factor_mod._percentile([float(value) for value in clean], 0.01)
    high = factor_mod._percentile([float(value) for value in clean], 0.99)
    if low is None or high is None:
        return None
    clipped = np.clip(clean, float(low), float(high))
    centered = clipped - float(np.mean(clipped))
    scale = float(np.max(np.abs(centered))) if len(centered) else 0.0
    if not math.isfinite(scale) or scale <= 0.0:
        return None
    scaled = centered / scale
    variance = float(np.mean(scaled * scaled))
    if variance <= 0.0:
        return None
    return scaled / math.sqrt(variance)


def _stable_pearson(xs: np.ndarray, ys: np.ndarray) -> float | None:
    if len(xs) < 2 or len(xs) != len(ys):
        return None
    x = np.asarray(xs, dtype=np.float64)
    y = np.asarray(ys, dtype=np.float64)
    mask = np.isfinite(x) & np.isfinite(y)
    if int(mask.sum()) < 2:
        return None
    x = x[mask]
    y = y[mask]
    x = x - float(np.mean(x))
    y = y - float(np.mean(y))
    x_scale = float(np.max(np.abs(x))) if len(x) else 0.0
    y_scale = float(np.max(np.abs(y))) if len(y) else 0.0
    if not math.isfinite(x_scale) or not math.isfinite(y_scale) or x_scale <= 0.0 or y_scale <= 0.0:
        return None
    x = x / x_scale
    y = y / y_scale
    cov = float(np.sum(x * y))
    vx = float(np.sum(x * x))
    vy = float(np.sum(y * y))
    if vx <= 0.0 or vy <= 0.0:
        return None
    return cov / math.sqrt(vx * vy)


def _quantile_means_from_ordered_returns(values: list[float], quantiles: int) -> list[float | None]:
    if not values:
        return []
    bucket_count = max(2, int(quantiles))
    means: list[float | None] = []
    for index in range(bucket_count):
        start = math.floor(index * len(values) / bucket_count)
        end = math.floor((index + 1) * len(values) / bucket_count)
        bucket = values[start:end]
        means.append(sum(bucket) / len(bucket) if bucket else None)
    return means


def _evidence_from_state(candidate: PrepCandidate, state: dict[str, Any], horizon: int, min_samples_per_date: int) -> dict[str, Any]:
    if state["samples"] < min_samples_per_date:
        return _insufficient(candidate, horizon, "insufficient_rows", int(state["samples"]))
    if len(state["daily"]) < 2:
        return _insufficient(candidate, horizon, "insufficient_nonoverlap_dates", int(state["samples"]))
    rank_ics = state["rank_ics"]
    rounded_daily_rank_ics = [row.get("rank_ic") for row in state["daily"] if row.get("rank_ic") is not None]
    raw_rank_ics = state["raw_rank_ics"]
    quantile_averages: list[float | None] = []
    for index in range(5):
        values = [row[index] for row in state["quantile_history"] if len(row) > index and row[index] is not None]
        quantile_averages.append(sum(values) / len(values) if values else None)
    comparable_steps = 0
    monotonic_steps = 0
    for left, right in zip(quantile_averages, quantile_averages[1:]):
        if left is None or right is None:
            continue
        comparable_steps += 1
        if left >= right:
            monotonic_steps += 1
    monotonicity_score = monotonic_steps / comparable_steps if comparable_steps else None
    return {
        "factor_id": candidate.factor_id,
        "family": candidate.family,
        "split": "calibration",
        "horizon_days": horizon,
        "status": "measured",
        "samples": int(state["samples"]),
        "dates": len(state["daily"]),
        "rank_ic": factor_mod._round(sum(rank_ics) / len(rank_ics), 6) if rank_ics else None,
        "raw_rank_ic": factor_mod._round(sum(raw_rank_ics) / len(raw_rank_ics), 6) if raw_rank_ics else None,
        "icir": factor_mod._round(factor_mod._icir(rank_ics), 6),
        "t_stat_monthly_nonoverlap": non_overlapping_t_stat(rounded_daily_rank_ics),
        "positive_ic_ratio": factor_mod._round(sum(1 for value in rank_ics if value > 0) / len(rank_ics), 4) if rank_ics else None,
        "monotonicity": factor_mod._round(monotonicity_score, 4),
        "top_bottom_spread": factor_mod._round(sum(state["spreads"]) / len(state["spreads"]), 6) if state["spreads"] else None,
        "top_beats_bottom_ratio": (
            factor_mod._round(sum(1 for t, b in zip(state["top_returns"], state["bottom_returns"]) if t > b) / len(state["top_returns"]), 4)
            if state["top_returns"]
            else None
        ),
        "half_life_days": factor_mod._round(factor_mod._rank_ic_half_life(rank_ics), 4),
        "avg_monthly_turnover_top_quintile": top_quintile_turnover(state["turnover_rows"], higher_is_better=True),
        "coverage_neutralized_samples": None,
        "direction_policy": "calibration_uses_higher_is_better; full run must lock direction from IS Rank IC",
        "reason": None,
    }


def _evaluate_factor_rows(
    candidate: PrepCandidate,
    *,
    rows: list[dict[str, Any]],
    horizon: int,
    min_samples_per_date: int,
) -> dict[str, Any]:
    if len(rows) < min_samples_per_date:
        return _insufficient(candidate, horizon, "insufficient_rows", len(rows))
    result = evaluate_factor_panel(
        rows,
        factor=candidate.factor_id,
        higher_is_better=True,
        min_samples_per_date=min_samples_per_date,
        neutralize_preset="full",
    )
    daily = result.get("daily") or []
    if len(daily) < 2:
        return _insufficient(candidate, horizon, "insufficient_nonoverlap_dates", len(rows))
    metrics = result.get("metrics") or {}
    summary = result.get("summary") or {}
    rank_ic_values = [item.get("rank_ic") for item in daily]
    return {
        "factor_id": candidate.factor_id,
        "family": candidate.family,
        "split": "calibration",
        "horizon_days": horizon,
        "status": "measured",
        "samples": result.get("samples"),
        "dates": len(daily),
        "rank_ic": metrics.get("rank_ic"),
        "raw_rank_ic": metrics.get("raw_rank_ic"),
        "icir": metrics.get("icir"),
        "t_stat_monthly_nonoverlap": non_overlapping_t_stat(rank_ic_values),
        "positive_ic_ratio": summary.get("positive_rank_ic_ratio"),
        "monotonicity": metrics.get("quantile_monotonicity"),
        "top_bottom_spread": metrics.get("long_short_spread"),
        "top_beats_bottom_ratio": metrics.get("top_beats_bottom_ratio"),
        "half_life_days": metrics.get("decay_half_life_days"),
        "avg_monthly_turnover_top_quintile": top_quintile_turnover(rows, higher_is_better=True),
        "coverage_neutralized_samples": (result.get("coverage") or {}).get("neutralized_samples"),
        "direction_policy": "calibration_uses_higher_is_better; full run must lock direction from IS Rank IC",
        "reason": None,
    }


__all__ = [
    "_factor_operator_names",
    "_factor_compute_ast",
    "_candidate_values",
    "_evaluate_candidates_batch",
    "_empty_eval_state",
    "_shared_evaluation_base",
    "_factor_values_for_date",
    "_evaluate_date_batch",
    "_append_empty_daily",
    "_append_turnover_rows",
    "_design_matrix_for_indices",
    "_append_daily",
    "_raw_pearson_signal",
    "_stable_winsorized_zscores",
    "_stable_pearson",
    "_quantile_means_from_ordered_returns",
    "_evidence_from_state",
    "_evaluate_factor_rows",
    "_evaluation_rows",
]
