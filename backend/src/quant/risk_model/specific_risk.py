from __future__ import annotations

import math
from collections import defaultdict
from datetime import date
from typing import Any

from src.config import risk_model_config as cfg
from src.quant.risk_model.ewma import ewma_variance
from src.utils.coercion import to_float
from src.utils.dates import iso_date_value as _date_value


def specific_risk(
    specific_returns: list[dict[str, Any]],
    *,
    halflife: int = cfg.RISK_MODEL_CNE5_SPECIFIC_RISK_HALFLIFE_DAYS,
    min_observations: int = cfg.RISK_MODEL_CNE5_SPECIFIC_RISK_MIN_OBSERVATIONS,
    shrinkage_weight: float = cfg.RISK_MODEL_CNE5_SPECIFIC_RISK_SHRINKAGE_WEIGHT,
) -> dict[str, Any]:
    """Estimate idiosyncratic variance with Bayesian structural shrinkage."""
    raw = specific_risk_raw_statistics(
        specific_returns,
        halflife=halflife,
        min_observations=min_observations,
    )
    return specific_risk_from_raw_statistics(
        raw,
        halflife=halflife,
        min_observations=min_observations,
        shrinkage_weight=shrinkage_weight,
    )


def specific_risk_raw_statistics(
    specific_returns: list[dict[str, Any]],
    *,
    halflife: int = cfg.RISK_MODEL_CNE5_SPECIFIC_RISK_HALFLIFE_DAYS,
    min_observations: int = cfg.RISK_MODEL_CNE5_SPECIFIC_RISK_MIN_OBSERVATIONS,
) -> list[dict[str, Any]]:
    """Reduce one stock chunk to the small sufficient statistics for shrinkage."""

    grouped = _specific_return_groups(specific_returns)
    raw: list[dict[str, Any]] = []
    for code in sorted(grouped):
        rows = grouped[code]
        values = [row["specific_return"] for row in rows]
        raw.append(
            {
                "ts_code": code,
                "industry_code": _latest_value(rows, "industry_code") or "UNKNOWN",
                "observations": len(values),
                "raw_variance": (
                    ewma_variance(values, int(halflife))
                    if len(values) >= int(min_observations)
                    else None
                ),
            }
        )
    return raw


def specific_risk_from_raw_statistics(
    raw_statistics: list[dict[str, Any]],
    *,
    halflife: int = cfg.RISK_MODEL_CNE5_SPECIFIC_RISK_HALFLIFE_DAYS,
    min_observations: int = cfg.RISK_MODEL_CNE5_SPECIFIC_RISK_MIN_OBSERVATIONS,
    shrinkage_weight: float = cfg.RISK_MODEL_CNE5_SPECIFIC_RISK_SHRINKAGE_WEIGHT,
) -> dict[str, Any]:
    """Apply the all-market/industry shrinkage pass to chunked statistics."""

    raw = {
        str(item.get("ts_code") or "").upper(): dict(item)
        for item in raw_statistics
        if item.get("ts_code")
    }
    by_industry: dict[str, list[float]] = defaultdict(list)
    for item in raw.values():
        variance = item.get("raw_variance")
        if variance is not None:
            by_industry[str(item.get("industry_code") or "UNKNOWN")].append(float(variance))

    industry_mean = {industry: float(sum(values) / len(values)) for industry, values in by_industry.items() if values}
    market_values = [value for values in by_industry.values() for value in values]
    market_mean = float(sum(market_values) / len(market_values)) if market_values else None
    rows_out: list[dict[str, Any]] = []
    for code in sorted(raw):
        item = raw[code]
        target = industry_mean.get(item["industry_code"], market_mean)
        missing_reasons: list[str] = []
        status = "estimated"
        final_variance: float | None
        if item["raw_variance"] is None:
            missing_reasons.append("insufficient_history")
            if target is None:
                final_variance = None
                status = "missing"
            else:
                final_variance = target
                status = "structural_estimate"
        elif target is None:
            final_variance = item["raw_variance"]
        else:
            final_variance = (1.0 - float(shrinkage_weight)) * item["raw_variance"] + float(shrinkage_weight) * target
        rows_out.append(
            {
                "ts_code": code,
                "industry_code": item["industry_code"],
                "variance": final_variance,
                "volatility": math.sqrt(final_variance) if final_variance is not None and final_variance >= 0 else None,
                "raw_variance": item["raw_variance"],
                "shrink_target": target,
                "shrinkage_weight": float(shrinkage_weight) if item["raw_variance"] is not None and target is not None else None,
                "observations": item["observations"],
                "status": status,
                "missing": bool(missing_reasons),
                "missing_reasons": missing_reasons,
                "method": "ewma_shrunk_to_industry_mean" if status == "estimated" else status,
            }
        )
    return {
        "rows": rows_out,
        "diagnostics": {
            "count": len(rows_out),
            "estimated_count": sum(1 for row in rows_out if row["status"] == "estimated"),
            "structural_estimate_count": sum(1 for row in rows_out if row["status"] == "structural_estimate"),
            "missing_count": sum(1 for row in rows_out if row["status"] == "missing"),
            "industry_count": len(industry_mean),
            "halflife": int(halflife),
            "min_observations": int(min_observations),
            "shrinkage_weight": float(shrinkage_weight),
        },
        "method": "CNE5 specific risk: EWMA idiosyncratic variance with Bayesian shrinkage toward same-industry structural mean",
    }


def _specific_return_groups(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        code = str(row.get("ts_code") or "").upper()
        value = to_float(row.get("specific_return") if "specific_return" in row else row.get("ret"))
        if not code or value is None:
            continue
        grouped[code].append(
            {
                "trade_date": _date_value(row.get("trade_date") or row.get("as_of")),
                "specific_return": value,
                "industry_code": row.get("industry_code"),
            }
        )
    for code in grouped:
        grouped[code].sort(key=lambda item: item["trade_date"] or date.min)
    return grouped


def _latest_value(rows: list[dict[str, Any]], key: str) -> Any:
    for row in reversed(rows):
        value = row.get(key)
        if value not in (None, ""):
            return value
    return None
