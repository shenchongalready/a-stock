from __future__ import annotations

from datetime import date
from typing import Any, Mapping, Sequence

import numpy as np

from src.repositories import pit_data_repository
from src.utils.coercion import to_float
from src.utils.dates import flexible_date_value as date_value


def prepared_rows(
    *,
    codes: Sequence[str],
    alpha_by_code: Mapping[str, float],
    previous_weights: Mapping[str, float],
    benchmark_weights: Mapping[str, float],
    specific: Mapping[str, dict[str, Any]],
    styles: Mapping[str, dict[str, Any]],
    context: Mapping[str, dict[str, Any]],
    factors: Sequence[str],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    missing: dict[str, Any] = {}
    rows: list[dict[str, Any]] = []
    for code in codes:
        exposure = asset_exposure(factors=factors, styles=styles.get(code, {}), context=context.get(code, {}))
        reason = missing_reason(code, alpha_by_code, previous_weights, benchmark_weights, specific, context, exposure)
        if reason:
            record_missing(missing, reason, code)
            continue
        rows.append(
            {
                "ts_code": code,
                "raw_alpha": float(to_float(alpha_by_code.get(code)) or 0.0),
                "benchmark_weight": float(benchmark_weights[code]),
                "previous_weight": float(previous_weights[code]),
                "specific_variance": float(specific[code]["var"]),
                "mcap": float(context[code]["mcap"]),
                "industry_code": str(context[code]["industry_code"]),
                "exposures": exposure,
            }
        )
    renormalize(rows, "benchmark_weight")
    renormalize(rows, "previous_weight")
    return rows, missing


def asset_exposure(*, factors: Sequence[str], styles: Mapping[str, Any], context: Mapping[str, Any]) -> dict[str, float | None]:
    industry = context.get("industry_code")
    exposure: dict[str, float | None] = {}
    for factor in factors:
        if factor == "country":
            exposure[factor] = 1.0
        elif factor.startswith("industry:"):
            exposure[factor] = 1.0 if industry and factor == f"industry:{industry}" else 0.0
        elif factor.startswith("style:"):
            exposure[factor] = to_float(styles.get(factor.replace("style:", "", 1)))
        else:
            exposure[factor] = to_float(styles.get(factor))
    return exposure


def factor_covariance(rows: list[dict[str, Any]]) -> tuple[list[str], list[list[float]]]:
    factors = sorted({str(row.get("factor_i")) for row in rows if row.get("factor_i")} | {str(row.get("factor_j")) for row in rows if row.get("factor_j")})
    idx = {factor: pos for pos, factor in enumerate(factors)}
    matrix = np.zeros((len(factors), len(factors)), dtype=float)
    for row in rows:
        i, j = idx.get(str(row.get("factor_i"))), idx.get(str(row.get("factor_j")))
        value = to_float(row.get("cov"))
        if i is not None and j is not None and value is not None:
            matrix[i, j] = matrix[j, i] = float(value)
    return factors, matrix.tolist()


def normalize_constituent_weights(rows: list[dict[str, Any]]) -> dict[str, float]:
    """Index constituents -> normalized weights. Extracted verbatim from benchmark_weights
    so callers that batch-load constituents (e.g. attribution PIT) reuse the exact same
    normalization (>2.0 sum => divide by 100, then renormalize by positive total)."""
    weights = {code(row.get("ts_code")): float(to_float(row.get("weight")) or 0.0) for row in rows if code(row.get("ts_code"))}
    if sum(weights.values()) > 2.0:
        weights = {item_code: value / 100.0 for item_code, value in weights.items()}
    total = sum(value for value in weights.values() if value > 0)
    return {item_code: value / total for item_code, value in weights.items() if total > 0 and value > 0}


def benchmark_weights(index_code: str, as_of: date) -> dict[str, float]:
    return normalize_constituent_weights(pit_data_repository.constituents_as_of(index_code, as_of))


def specific_risk(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {code(row.get("ts_code")): row for row in rows if code(row.get("ts_code")) and to_float(row.get("var")) is not None}


def style_exposures(rows: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for row in rows:
        item_code, factor, value = code(row.get("ts_code")), str(row.get("factor") or ""), to_float(row.get("value"))
        if item_code and factor and value is not None:
            out.setdefault(item_code, {})[factor] = float(value)
    return out


def missing_reason(
    item_code: str,
    alpha: Mapping[str, float],
    prev: Mapping[str, float],
    bench: Mapping[str, float],
    specific: Mapping[str, Any],
    context: Mapping[str, Any],
    exposure: Mapping[str, Any],
) -> str | None:
    if to_float(alpha.get(item_code)) is None:
        return "missing_alpha"
    if to_float(prev.get(item_code)) is None:
        return "missing_previous_weight"
    if to_float(bench.get(item_code)) is None:
        return "missing_benchmark_weight"
    if item_code not in specific:
        return "missing_specific_risk"
    if item_code not in context or to_float(context[item_code].get("mcap")) is None:
        return "missing_market_cap"
    if not context[item_code].get("industry_code"):
        return "missing_industry"
    if any(to_float(value) is None for value in exposure.values()):
        return "missing_factor_exposure"
    return None


def record_missing(missing: dict[str, Any], reason: str, item_code: str) -> None:
    bucket = missing.setdefault(reason, {"count": 0, "samples": []})
    bucket["count"] += 1
    if len(bucket["samples"]) < 5:
        bucket["samples"].append(item_code)


def renormalize(rows: list[dict[str, Any]], field: str) -> None:
    total = sum(float(row[field]) for row in rows)
    if total > 0:
        for row in rows:
            row[field] = float(row[field]) / total


def max_date(rows: Sequence[Mapping[str, Any]], field: str) -> str | None:
    values = [date_value(row.get(field)) for row in rows]
    valid = [value for value in values if value is not None]
    return max(valid).isoformat() if valid else None


def as_of_date(value: date | str) -> date:
    parsed = date_value(value)
    if parsed is None:
        raise ValueError(f"invalid as_of date: {value}")
    return parsed


def code(value: Any) -> str:
    return str(value or "").strip().upper()
