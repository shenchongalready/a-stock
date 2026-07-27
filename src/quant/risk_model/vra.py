from __future__ import annotations

import math
from bisect import bisect_left
from datetime import date
from typing import Any

import numpy as np

from src.config import risk_model_config as cfg
from src.utils.coercion import to_float
from src.utils.dates import iso_date_value as _date_value


VRA_BLOCKS = ("global", "country", "style", "industry")

def factor_covariance_bias_observations(
    factor_returns: list[dict[str, Any]],
    covariance_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Compute daily realized/forecast bias using latest forecast_date < t."""
    variances = _diagonal_variances_by_date(covariance_rows)
    forecast_dates = sorted(variances)
    returns_by_date = _factor_returns_by_date(factor_returns)
    observations: list[dict[str, Any]] = []
    for trade_date in sorted(returns_by_date):
        forecast_date = _previous_forecast_date(forecast_dates, trade_date)
        if forecast_date is None:
            continue
        squared_by_block: dict[str, list[float]] = {block: [] for block in VRA_BLOCKS}
        for factor, factor_return in returns_by_date[trade_date].items():
            variance = variances.get(forecast_date, {}).get(factor)
            if variance is None or variance <= 0:
                continue
            squared = float(factor_return) ** 2 / float(variance)
            squared_by_block["global"].append(squared)
            squared_by_block[_factor_block(factor)].append(squared)
        csv = {block: _csv(values) for block, values in squared_by_block.items() if values}
        if not csv:
            continue
        observations.append(
            {
                "trade_date": trade_date,
                "forecast_date": forecast_date,
                "csv": csv,
                "counts": {block: len(values) for block, values in squared_by_block.items() if values},
                "method": "sqrt(mean((factor_return / predicted_sigma_t_minus_1)^2))",
                "pit": "uses latest covariance forecast_date < trade_date",
            }
        )
    return observations

def vra_lambdas_from_bias_observations(
    observations: list[dict[str, Any]],
    *,
    halflife: int = cfg.RISK_MODEL_VRA_HALFLIFE_DAYS,
    trailing_window_days: int | None = cfg.RISK_MODEL_VRA_TRAILING_WINDOW_DAYS,
    blocks: tuple[str, ...] = VRA_BLOCKS,
) -> list[dict[str, Any]]:
    """Compute VRA lambda_t using only bias observations before t."""
    history: dict[str, list[tuple[date, float]]] = {block: [] for block in blocks}
    window_start_index: dict[str, int] = {block: 0 for block in blocks}
    out: list[dict[str, Any]] = []
    for observation in sorted(observations, key=lambda row: _date_value(row.get("trade_date")) or date.min):
        trade_date = _date_value(observation.get("trade_date"))
        if trade_date is None:
            continue
        history_values: dict[str, list[float]] = {}
        for block in blocks:
            rows = history.get(block, [])
            if trailing_window_days is None:
                values = [value for _, value in rows]
            else:
                window = max(int(trailing_window_days), 1)
                start_index = window_start_index.get(block, 0)
                while start_index < len(rows) and (trade_date - rows[start_index][0]).days > window:
                    start_index += 1
                window_start_index[block] = start_index
                values = [value for _, value in rows[start_index:]]
            history_values[block] = values
        lambdas = {
            block: _lambda_from_squared_csv(history_values.get(block, []), int(halflife))
            for block in blocks
        }
        out.append(
            {
                "trade_date": trade_date,
                "lambda": lambdas,
                "prior_observations": {block: len(history_values.get(block, [])) for block in blocks},
                "halflife": int(halflife),
                "trailing_window_days": int(trailing_window_days) if trailing_window_days is not None else None,
                "pit": "lambda_t uses observations with date < t only",
            }
        )
        csv = observation.get("csv") if isinstance(observation.get("csv"), dict) else {}
        for block in blocks:
            value = to_float(csv.get(block))
            if value is not None and math.isfinite(value):
                history.setdefault(block, []).append((trade_date, float(value) ** 2))
    return out

def vra_lambda_panel(
    factor_returns: list[dict[str, Any]],
    covariance_rows: list[dict[str, Any]],
    *,
    halflife: int = cfg.RISK_MODEL_VRA_HALFLIFE_DAYS,
    trailing_window_days: int | None = cfg.RISK_MODEL_VRA_TRAILING_WINDOW_DAYS,
) -> dict[str, Any]:
    observations = factor_covariance_bias_observations(factor_returns, covariance_rows)
    lambdas = vra_lambdas_from_bias_observations(observations, halflife=halflife, trailing_window_days=trailing_window_days)
    return {
        "observations": observations,
        "lambdas": lambdas,
        "halflife": int(halflife),
        "trailing_window_days": int(trailing_window_days) if trailing_window_days is not None else None,
        "method": "RM-002-C VRA shadow lambda from PIT factor covariance bias",
    }

def apply_vra_scaling_to_covariance_rows(
    covariance_rows: list[dict[str, Any]],
    lambda_rows: list[dict[str, Any]],
    *,
    mode: str = cfg.RISK_MODEL_VRA_MODE,
    active_blocks: tuple[str, ...] = cfg.RISK_MODEL_VRA_BLOCKS,
) -> list[dict[str, Any]]:
    """Return shadow covariance rows scaled by VRA lambda."""
    normalized_mode = _validate_mode(mode)
    normalized_blocks = _validate_active_blocks(active_blocks)
    if normalized_mode == "off":
        return [dict(row) for row in covariance_rows]
    lambda_by_date = {
        day: row.get("lambda") if isinstance(row.get("lambda"), dict) else {}
        for row in lambda_rows
        for day in [_date_value(row.get("trade_date"))]
        if day is not None
    }
    out: list[dict[str, Any]] = []
    for row in covariance_rows:
        trade_date = _date_value(row.get("trade_date") or row.get("forecast_date") or row.get("as_of"))
        factor_i = str(row.get("factor_i") or row.get("factor") or "")
        factor_j = str(row.get("factor_j") or factor_i)
        cov = to_float(row.get("cov") if "cov" in row else row.get("variance"))
        if trade_date is None or not factor_i or not factor_j or cov is None:
            continue
        lambdas = lambda_by_date.get(trade_date, {})
        scale_i = _factor_lambda(factor_i, lambdas, normalized_mode, normalized_blocks)
        scale_j = _factor_lambda(factor_j, lambdas, normalized_mode, normalized_blocks)
        scaled = float(cov) * scale_i * scale_j
        out.append(
            {
                **row,
                "trade_date": trade_date,
                "factor_i": factor_i,
                "factor_j": factor_j,
                "cov": scaled,
                "base_cov": float(cov),
                "vra_mode": normalized_mode,
                "vra_scale_i": scale_i,
                "vra_scale_j": scale_j,
            }
        )
    return out

def factor_covariance_bias_summary(
    factor_returns: list[dict[str, Any]],
    covariance_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    records = factor_covariance_bias_records(factor_returns, covariance_rows)
    by_block = {block: [record["z"] for record in records if record["block"] == block] for block in ("country", "style", "industry")}
    return {
        "overall": _standardized_stats([record["z"] for record in records]),
        "by_block": {block: _standardized_stats(values) for block, values in by_block.items()},
        "records": records,
        "method": "factor return / sqrt(latest covariance diagonal with forecast_date < return_date)",
    }

def factor_covariance_bias_records(
    factor_returns: list[dict[str, Any]],
    covariance_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    variances = _diagonal_variances_by_date(covariance_rows)
    forecast_dates = sorted(variances)
    returns_by_date = _factor_returns_by_date(factor_returns)
    out: list[dict[str, Any]] = []
    for trade_date in sorted(returns_by_date):
        forecast_date = _previous_forecast_date(forecast_dates, trade_date)
        if forecast_date is None:
            continue
        for factor, factor_return in returns_by_date[trade_date].items():
            variance = variances.get(forecast_date, {}).get(factor)
            if variance is None or variance <= 0:
                continue
            out.append({
                "trade_date": trade_date,
                "forecast_date": forecast_date,
                "factor": factor,
                "block": _factor_block(factor),
                "ret": factor_return,
                "variance": variance,
                "z": float(factor_return) / math.sqrt(float(variance)),
            })
    return out

def _diagonal_variances_by_date(rows: list[dict[str, Any]]) -> dict[date, dict[str, float]]:
    out: dict[date, dict[str, float]] = {}
    for row in rows:
        trade_date = _date_value(row.get("trade_date") or row.get("forecast_date") or row.get("as_of"))
        if trade_date is None:
            continue
        factor_i = str(row.get("factor_i") or row.get("factor") or "")
        factor_j = str(row.get("factor_j") or factor_i)
        if not factor_i or factor_i != factor_j:
            continue
        variance = to_float(row.get("cov") if "cov" in row else row.get("variance"))
        if variance is None or variance <= 0:
            continue
        out.setdefault(trade_date, {})[factor_i] = float(variance)
    return out

def _factor_returns_by_date(rows: list[dict[str, Any]]) -> dict[date, dict[str, float]]:
    out: dict[date, dict[str, float]] = {}
    for row in rows:
        trade_date = _date_value(row.get("trade_date") or row.get("as_of"))
        factor = str(row.get("factor") or "")
        value = to_float(row.get("ret") if "ret" in row else row.get("return"))
        if trade_date is None or not factor or value is None:
            continue
        out.setdefault(trade_date, {})[factor] = float(value)
    return out

def _previous_forecast_date(forecast_dates: list[date], trade_date: date) -> date | None:
    index = bisect_left(forecast_dates, trade_date) - 1
    return forecast_dates[index] if index >= 0 else None

def _factor_block(factor: str) -> str:
    if factor == "country":
        return "country"
    if factor.startswith("industry:"):
        return "industry"
    return "style"

def _factor_lambda(factor: str, lambdas: dict[str, Any], mode: str, active_blocks: tuple[str, ...]) -> float:
    if mode == "off":
        return 1.0
    if mode == "global":
        return _lambda_value(lambdas.get("global"))
    block = _factor_block(factor)
    return _lambda_value(lambdas.get(block)) if block in active_blocks else 1.0

def _lambda_value(value: Any) -> float:
    parsed = to_float(value)
    if parsed is None or not math.isfinite(parsed) or parsed <= 0:
        return 1.0
    return float(parsed)

def _validate_mode(mode: str) -> str:
    normalized = str(mode or "off").strip().lower()
    if normalized not in {"off", "global", "block"}:
        raise ValueError("VRA mode must be one of off/global/block")
    return normalized

def _validate_active_blocks(blocks: tuple[str, ...]) -> tuple[str, ...]:
    allowed = {"country", "style", "industry"}
    normalized = tuple(dict.fromkeys(str(block).strip().lower() for block in blocks if str(block).strip()))
    invalid = [block for block in normalized if block not in allowed]
    if invalid:
        raise ValueError(f"VRA blocks contain unsupported values: {invalid}")
    return normalized

def _csv(values: list[float]) -> float:
    return float(math.sqrt(sum(values) / len(values)))

def _lambda_from_squared_csv(values: list[float], halflife: int) -> float:
    if not values:
        return 1.0
    arr = np.asarray(values, dtype=float)
    weights = _ewma_weights(len(arr), halflife)
    return float(math.sqrt(max(float(np.sum(arr * weights)), 0.0)))

def _history_values(rows: list[tuple[date, float]], trade_date: date, trailing_window_days: int | None) -> list[float]:
    if trailing_window_days is None:
        return [value for day, value in rows if day < trade_date]
    return [value for day, value in rows if day < trade_date and (trade_date - day).days <= max(int(trailing_window_days), 1)]

def _standardized_stats(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0, "mean": None, "std": None}
    arr = np.asarray(values, dtype=float)
    return {"n": int(arr.size), "mean": float(np.mean(arr)), "std": float(np.std(arr, ddof=0))}

def _ewma_weights(length: int, halflife: int) -> np.ndarray:
    if length <= 0:
        return np.asarray([], dtype=float)
    decay = 0.5 ** (1.0 / max(float(halflife), 1.0))
    ages = np.arange(length - 1, -1, -1, dtype=float)
    weights = decay ** ages
    return weights / weights.sum()
