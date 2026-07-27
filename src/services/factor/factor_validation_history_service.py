from __future__ import annotations

from datetime import date
from typing import Any

from src.infrastructure.postgres import fetch_all
from src.quant.factors import get_factor
from src.services.factor.factor_validation_result import summarize_validation_rows


def read_factor_validation_history(
    factor_id: str,
    *,
    horizon_days: int = 20,
    window_days: int = 365,
    quantiles: int = 5,
    min_samples_per_date: int = 20,
) -> dict[str, Any]:
    """Read the persisted Lab IC series; never compute, enqueue, or write."""
    definition = get_factor(str(factor_id).strip().lower())
    params = {
        "factor": definition.id,
        "horizon_days": int(horizon_days),
        "window_days": int(window_days),
        "quantiles": int(quantiles),
        "min_samples_per_date": int(min_samples_per_date),
    }
    rows = fetch_all(
        """
        SELECT trade_date, samples, ic, rank_ic, top_return, bottom_return, spread,
               generated_at, data_latest_date, query_version
        FROM factor_validation_daily_stats
        WHERE factor = :factor
          AND horizon_days = :horizon_days
          AND window_days = :window_days
          AND quantiles = :quantiles
          AND min_samples_per_date = :min_samples_per_date
          AND data_latest_date = (
              SELECT MAX(data_latest_date)
              FROM factor_validation_daily_stats
              WHERE factor = :factor
                AND horizon_days = :horizon_days
                AND window_days = :window_days
                AND quantiles = :quantiles
                AND min_samples_per_date = :min_samples_per_date
          )
        ORDER BY trade_date
        """,
        params,
    )
    summary = summarize_validation_rows(rows)
    versions = sorted({str(row["query_version"]) for row in rows if row.get("query_version")})
    latest_dates = [row.get("data_latest_date") for row in rows if isinstance(row.get("data_latest_date"), date)]
    return {
        "factor": definition.id,
        "available": bool(rows),
        "points": summary.pop("ic_series"),
        "stats": summary,
        "query_version": versions[0] if len(versions) == 1 else ("mixed" if versions else None),
        "data_latest_date": max(latest_dates).isoformat() if latest_dates else None,
        "horizon_days": params["horizon_days"],
        "window_days": params["window_days"],
        "quantiles": params["quantiles"],
        "min_samples_per_date": params["min_samples_per_date"],
    }
