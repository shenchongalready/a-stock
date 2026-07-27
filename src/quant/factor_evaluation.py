"""Pure factor evaluation bench for FACTOR-SCIENCE style workflows."""
from __future__ import annotations

from typing import Any

from src.services.factor import factor_service


def evaluate_factor_panel(
    rows: list[dict[str, Any]],
    *,
    factor: str = "custom",
    higher_is_better: bool = True,
    quantiles: int = 5,
    min_samples_per_date: int = 20,
    neutralize_preset: str = "full",
    neutralize_factors: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Evaluate injected factor rows without touching DB or external services.

    Expected row fields: trade_date, ts_code, factor_value or signal,
    fwd_return, industry, total_mv, and risk_exposures with the 10 style
    exposures. The implementation reuses the NEUTRALIZE-001 risk-model
    neutralization path in factor_service.
    """
    cleaned: list[dict[str, Any]] = []
    for row in rows:
        value = factor_service._to_float(row.get("signal") if row.get("signal") is not None else row.get("factor_value"))
        fwd_return = factor_service._to_float(row.get("fwd_return"))
        if value is None or fwd_return is None:
            continue
        signal = value if higher_is_better else -value
        cleaned.append({**row, "signal": signal, "fwd_return": fwd_return})

    daily, summary, coverage = factor_service._summarize_validation_detail(
        factor=factor,
        cleaned=cleaned,
        quantiles=quantiles,
        min_samples_per_date=min_samples_per_date,
        neutralize_preset=neutralize_preset,
        neutralize_factors=neutralize_factors,
    )
    metrics = {
        "rank_ic": summary.get("mean_rank_ic"),
        "raw_rank_ic": summary.get("raw_mean_rank_ic"),
        "icir": summary.get("icir"),
        "t_stat": summary.get("rank_ic_t_stat"),
        "decay_half_life_days": summary.get("rank_ic_half_life_days"),
        "quantile_monotonicity": summary.get("quantile_monotonicity_score"),
        "long_short_spread": summary.get("mean_spread"),
        "top_beats_bottom_ratio": summary.get("top_beats_bottom_ratio"),
    }
    return {
        "factor": factor,
        "samples": len(cleaned),
        "daily": daily,
        "summary": summary,
        "metrics": metrics,
        "coverage": coverage,
    }
