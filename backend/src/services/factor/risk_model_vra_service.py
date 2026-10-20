from __future__ import annotations

from datetime import date
from typing import Any

from src.config import risk_model_config as cfg
from src.quant.risk_model.risk import factor_covariance
from src.quant.risk_model.vra import (
    apply_vra_scaling_to_covariance_rows,
    factor_covariance_bias_observations,
    vra_lambdas_from_bias_observations,
)
from src.utils.dates import iso_date_value as _date_value


def apply_vra_to_factor_covariance_result(
    as_of: date,
    covariance_result: dict[str, Any],
    factor_history: list[dict[str, Any]],
) -> dict[str, Any]:
    """Apply governed VRA as a post-processing layer over base covariance."""
    if cfg.RISK_MODEL_VRA_MODE == "off":
        return covariance_result
    covariance_rows = covariance_result.get("covariance_rows") or []
    if not covariance_rows:
        return covariance_result
    lambda_row = _lambda_row_for_as_of(as_of, factor_history)
    rows_with_date = [{**row, "trade_date": as_of} for row in covariance_rows]
    scaled_rows = apply_vra_scaling_to_covariance_rows(
        rows_with_date,
        [lambda_row],
        mode=cfg.RISK_MODEL_VRA_MODE,
        active_blocks=cfg.RISK_MODEL_VRA_BLOCKS,
    )
    clean_rows = [{"factor_i": row["factor_i"], "factor_j": row["factor_j"], "cov": row["cov"]} for row in scaled_rows]
    diagnostics = {
        **(covariance_result.get("diagnostics") or {}),
        "vra": {
            "mode": cfg.RISK_MODEL_VRA_MODE,
            "blocks": list(cfg.RISK_MODEL_VRA_BLOCKS),
            "halflife": cfg.RISK_MODEL_VRA_HALFLIFE_DAYS,
            "trailing_window_days": cfg.RISK_MODEL_VRA_TRAILING_WINDOW_DAYS,
            "lambda": lambda_row.get("lambda"),
            "pit": "lambda_as_of uses reconstructed base covariance bias observations with date < as_of",
        },
    }
    return {**covariance_result, "covariance_rows": clean_rows, "diagnostics": diagnostics}


def _lambda_row_for_as_of(as_of: date, factor_history: list[dict[str, Any]]) -> dict[str, Any]:
    base_covariance_rows = _base_covariance_rows_from_factor_history(as_of, factor_history)
    observations = factor_covariance_bias_observations(factor_history, base_covariance_rows)
    if not any(_date_value(row.get("trade_date")) == as_of for row in observations):
        observations.append({"trade_date": as_of, "csv": {}})
    lambdas = vra_lambdas_from_bias_observations(
        observations,
        halflife=cfg.RISK_MODEL_VRA_HALFLIFE_DAYS,
        trailing_window_days=cfg.RISK_MODEL_VRA_TRAILING_WINDOW_DAYS,
    )
    for row in reversed(lambdas):
        if _date_value(row.get("trade_date")) == as_of:
            return row
    return {
        "trade_date": as_of,
        "lambda": {block: 1.0 for block in ("global", "country", "style", "industry")},
        "prior_observations": {},
        "pit": "no prior bias observations; lambda defaults to 1",
    }


def _base_covariance_rows_from_factor_history(as_of: date, factor_history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    dates = sorted({day for row in factor_history for day in [_date_value(row.get("trade_date"))] if day is not None and day < as_of})
    rows_by_date: dict[date, list[dict[str, Any]]] = {}
    for row in factor_history:
        trade_date = _date_value(row.get("trade_date"))
        if trade_date is not None:
            rows_by_date.setdefault(trade_date, []).append(row)
    out: list[dict[str, Any]] = []
    cumulative: list[dict[str, Any]] = []
    for forecast_date in dates:
        cumulative.extend(rows_by_date.get(forecast_date, []))
        if len({row.get("trade_date") for row in cumulative}) < 2:
            continue
        try:
            covariance = factor_covariance(cumulative)
        except ValueError:
            continue
        out.extend({**row, "trade_date": forecast_date} for row in covariance.get("covariance_rows", []))
    return out
