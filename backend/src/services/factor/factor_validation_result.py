from __future__ import annotations

import math
from typing import Any, Iterable

import pandas as pd


def build_factor_metadata(definition: Any, request: dict[str, Any], *, query_version: str) -> dict[str, Any]:
    return {
        "query_version": query_version,
        "zoo": definition.zoo,
        "formula": definition.formula,
        "guard_status": definition.guard_status,
        "license": definition.license,
        "citation": definition.citation,
        "horizon_days": request["horizon_days"],
        "window_days": request["window_days"],
        "price_basis": "qfq",
        "adjustment_policy": "drop_symbol_on_any_missing_adj_factor",
    }


def calculate_validation_stats(
    *,
    values: pd.DataFrame,
    fwd_returns: pd.DataFrame,
    quantiles: int,
    min_samples_per_date: int,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    common_dates = values.index.intersection(fwd_returns.index)
    common_cols = values.columns.intersection(fwd_returns.columns)
    for trade_date in common_dates:
        signal = values.loc[trade_date, common_cols]
        returns = fwd_returns.loc[trade_date, common_cols]
        frame = pd.DataFrame({"signal": signal, "return": returns}).dropna()
        if len(frame) < min_samples_per_date:
            continue
        ranks = frame["signal"].rank(method="first")
        try:
            buckets = pd.qcut(ranks, quantiles, labels=False, duplicates="drop")
        except ValueError:
            continue
        top_bucket = int(max(buckets))
        bottom_bucket = int(min(buckets))
        top_return = float(frame.loc[buckets == top_bucket, "return"].mean())
        bottom_return = float(frame.loc[buckets == bottom_bucket, "return"].mean())
        rows.append(
            {
                "trade_date": trade_date,
                "samples": len(frame),
                "ic": _corr(frame["signal"], frame["return"]),
                "rank_ic": _corr(frame["signal"].rank(), frame["return"].rank()),
                "top_return": top_return,
                "bottom_return": bottom_return,
                "spread": top_return - bottom_return,
            }
        )
    return rows


def summarize_validation_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Build the shared Lab validation projection from persisted or fresh rows."""
    ic_values = [row.get("ic") for row in rows]
    spread_values = [row.get("spread") for row in rows]
    return {
        "ic_mean": _mean(ic_values),
        "rank_ic_mean": _mean(row.get("rank_ic") for row in rows),
        "top_bottom_spread": _mean(spread_values),
        "ir": _information_ratio(ic_values),
        "win_rate": _positive_ratio(spread_values),
        "sample_size": sum(int(row.get("samples") or 0) for row in rows),
        "ic_series": [
            {"date": _date_text(row.get("trade_date")), "ic": row.get("ic")}
            for row in rows
            if row.get("trade_date") is not None
        ],
    }


def _date_text(value: Any) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _corr(left: pd.Series, right: pd.Series) -> float | None:
    value = left.corr(right)
    return None if pd.isna(value) else float(value)


def _numbers(values: Iterable[Any]) -> list[float]:
    cleaned: list[float] = []
    for value in values:
        if value is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            cleaned.append(number)
    return cleaned


def _mean(values: Iterable[Any]) -> float | None:
    cleaned = _numbers(values)
    return float(sum(cleaned) / len(cleaned)) if cleaned else None


def _information_ratio(values: Iterable[Any]) -> float | None:
    cleaned = _numbers(values)
    if len(cleaned) < 2:
        return None
    mean_value = sum(cleaned) / len(cleaned)
    variance = sum((value - mean_value) ** 2 for value in cleaned) / (len(cleaned) - 1)
    std = variance**0.5
    return float(mean_value / std) if std else None


def _positive_ratio(values: Iterable[Any]) -> float | None:
    cleaned = _numbers(values)
    if not cleaned:
        return None
    return float(sum(1 for value in cleaned if value > 0) / len(cleaned))
