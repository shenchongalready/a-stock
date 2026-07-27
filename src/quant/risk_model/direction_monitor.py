from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable, Mapping

import numpy as np

from src.config import risk_model_config as cfg
from src.repositories import pit_data_repository
from src.utils.coercion import to_float


@dataclass(frozen=True)
class DirectionWindow:
    key: str
    trading_days: int | None


def default_direction_windows() -> tuple[DirectionWindow, ...]:
    return (
        DirectionWindow("1y", cfg.RISK_MODEL_DIRECTION_WINDOW_1Y_DAYS),
        DirectionWindow("3y", cfg.RISK_MODEL_DIRECTION_WINDOW_3Y_DAYS),
        DirectionWindow("full", None),
    )


def factor_direction_report(
    factor_return_rows: Iterable[Mapping[str, Any]],
    *,
    as_of: date | str | None = None,
    style_factors: Iterable[str] = cfg.RISK_MODEL_CNE5_STYLE_FACTORS,
    windows: Iterable[DirectionWindow] | None = None,
    min_observations: int = cfg.RISK_MODEL_DIRECTION_MIN_OBSERVATIONS,
    top_n: int = cfg.RISK_MODEL_DIRECTION_TOP_N_DAYS,
    trading_days_per_year: int = cfg.RISK_MODEL_DIRECTION_TRADING_DAYS_PER_YEAR,
) -> dict[str, Any]:
    """Measure style factor-return directions from persisted factor-return rows."""
    if min_observations <= 0:
        raise ValueError("min_observations must be > 0")
    if top_n <= 0:
        raise ValueError("top_n must be > 0")
    if trading_days_per_year <= 0:
        raise ValueError("trading_days_per_year must be > 0")
    cutoff = _date_value(as_of) if as_of is not None else None
    normalized = _normalize_rows(factor_return_rows, cutoff=cutoff)
    if cutoff is None:
        cutoff = max((row["trade_date"] for row in normalized), default=None)
    window_specs = tuple(windows or default_direction_windows())
    factors = tuple(style_factors)
    by_factor = {factor: [] for factor in factors}
    for row in normalized:
        if row["factor"] in by_factor:
            by_factor[row["factor"]].append(row)
    return {
        "status": "ok" if cutoff is not None else "insufficient_data",
        "as_of": cutoff.isoformat() if cutoff else None,
        "pit": "uses persisted factor_returns with trade_date <= as_of",
        "config": {
            "windows": [{"key": item.key, "trading_days": item.trading_days} for item in window_specs],
            "min_observations": int(min_observations),
            "top_n": int(top_n),
            "trading_days_per_year": int(trading_days_per_year),
        },
        "factors": {
            factor: {
                "status": "ok" if any(_window_rows(rows, window) for window in window_specs) else "missing",
                "windows": {
                    window.key: _window_metrics(
                        _window_rows(rows, window),
                        min_observations=min_observations,
                        top_n=top_n,
                        trading_days_per_year=trading_days_per_year,
                        configured_trading_days=window.trading_days,
                    )
                    for window in window_specs
                },
            }
            for factor, rows in by_factor.items()
        },
    }


def _normalize_rows(rows: Iterable[Mapping[str, Any]], *, cutoff: date | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows:
        trade_date = _date_value(row.get("trade_date"))
        factor = _style_name(row.get("factor"))
        value = to_float(row.get("ret"))
        if trade_date is None or factor is None or value is None:
            continue
        if cutoff is not None and trade_date > cutoff:
            continue
        out.append({"trade_date": trade_date, "factor": factor, "ret": float(value)})
    return sorted(out, key=lambda item: (item["factor"], item["trade_date"]))


def _window_rows(rows: list[dict[str, Any]], window: DirectionWindow) -> list[dict[str, Any]]:
    ordered = sorted(rows, key=lambda item: item["trade_date"])
    if window.trading_days is None:
        return ordered
    return ordered[-int(window.trading_days) :]


def _window_metrics(
    rows: list[dict[str, Any]],
    *,
    min_observations: int,
    top_n: int,
    trading_days_per_year: int,
    configured_trading_days: int | None,
) -> dict[str, Any]:
    if len(rows) < min_observations:
        return {
            "status": "insufficient",
            "reason": "insufficient_observations",
            "configured_trading_days": configured_trading_days,
            "observation_count": len(rows),
            "start_date": rows[0]["trade_date"].isoformat() if rows else None,
            "end_date": rows[-1]["trade_date"].isoformat() if rows else None,
        }
    values = np.asarray([row["ret"] for row in rows], dtype=float)
    mean = float(np.mean(values))
    sample_std = float(np.std(values, ddof=1)) if values.size > 1 else 0.0
    positive_values = np.asarray([value for value in values if value > 0], dtype=float)
    positive_sum = float(np.sum(positive_values)) if positive_values.size else 0.0
    top_sum = float(np.sum(np.sort(positive_values)[-top_n:])) if positive_values.size else 0.0
    return {
        "status": "ok",
        "configured_trading_days": configured_trading_days,
        "observation_count": int(values.size),
        "start_date": rows[0]["trade_date"].isoformat(),
        "end_date": rows[-1]["trade_date"].isoformat(),
        "cumulative_return": _arithmetic_cumulative_return(values),
        "compounded_cumulative_return": _compound_return(values),
        "daily_mean": mean,
        "annualized_return": mean * float(trading_days_per_year),
        "t_stat": _t_stat(mean, sample_std, int(values.size)),
        "ir": _ir(mean, sample_std, trading_days_per_year),
        "positive_day_ratio": float(np.sum(values > 0) / values.size),
        "top_n_positive_contribution_ratio": (top_sum / positive_sum) if positive_sum > 0 else None,
        "top_n": int(top_n),
    }


def _compound_return(values: np.ndarray) -> float:
    return float(np.prod(1.0 + values) - 1.0)


def _arithmetic_cumulative_return(values: np.ndarray) -> float:
    return float(np.sum(values))


def _t_stat(mean: float, sample_std: float, count: int) -> float | None:
    if count < 2 or sample_std <= 0:
        return None
    return float(mean / (sample_std / math.sqrt(count)))


def _ir(mean: float, sample_std: float, trading_days_per_year: int) -> float | None:
    if sample_std <= 0:
        return None
    return float((mean / sample_std) * math.sqrt(float(trading_days_per_year)))


def _style_name(value: Any) -> str | None:
    raw = str(value or "")
    if raw.startswith("style:"):
        raw = raw.removeprefix("style:")
    return raw if raw in set(cfg.RISK_MODEL_CNE5_STYLE_FACTORS) else None


def _date_value(value: Any) -> date | None:
    return pit_data_repository.date_value(value)
