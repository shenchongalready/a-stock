from __future__ import annotations

import math
from bisect import bisect_left
from datetime import date
from typing import Any

import numpy as np

from src.quant.risk_model.exposures import STYLE_FACTORS
from src.utils.coercion import to_float
from src.utils.dates import iso_date_value as _date_value


def align_lagged_exposure_returns(
    exposure_panels: list[dict[str, Any]],
    return_panels: list[dict[str, Any]],
    *,
    return_field: str = "excess_ret",
) -> list[dict[str, Any]]:
    """Join return panels to the latest strictly prior exposure panel.

    RM-3 uses end-of-day t-1 exposures to explain t returns.  The strict
    `< return_date` lookup is intentional: using same-day exposure/return pairs
    would leak information from the close into the cross-section regression.
    """
    exposure_items = sorted(
        [
            (panel_date, panel)
            for panel in exposure_panels
            for panel_date in [_date_value(panel.get("as_of"))]
            if panel_date is not None
        ],
        key=lambda item: item[0],
    )
    exposure_dates = [item[0] for item in exposure_items]
    result: list[dict[str, Any]] = []
    for return_panel in sorted(
        [panel for panel in return_panels if _date_value(panel.get("as_of")) is not None],
        key=lambda panel: _date_value(panel.get("as_of")) or date.min,
    ):
        return_date = _date_value(return_panel.get("as_of"))
        if return_date is None:
            continue
        prior_index = bisect_left(exposure_dates, return_date) - 1
        if prior_index < 0:
            continue
        exposure_panel = exposure_items[prior_index][1]
        exposure_by_code = {str(row.get("ts_code") or "").upper(): row for row in exposure_panel.get("rows", []) if row.get("ts_code")}
        for return_row in return_panel.get("rows", []):
            code = str(return_row.get("ts_code") or "").upper()
            exposure_row = exposure_by_code.get(code)
            if not exposure_row:
                continue
            result.append(
                _combined_row(
                    exposure_row,
                    return_row,
                    exposure_as_of=exposure_panel.get("as_of"),
                    return_as_of=return_panel.get("as_of"),
                    return_field=return_field,
                )
            )
    return result


def cross_section_factor_returns(
    rows: list[dict[str, Any]],
    *,
    style_factors: tuple[str, ...] | list[str] | None = None,
    return_field: str = "excess_ret",
    industry_constraint: bool = True,
) -> dict[str, Any]:
    """Estimate one-day factor returns from a PIT cross-section.

    The regression is WLS on individual excess returns with row weights equal to
    `sqrt(mcap)`, matching the CNE5-style large-cap-stabilized cross-section
    estimator.  Industry returns are identified by shifting the country return
    so the final industry factor returns have market-cap-weighted sum zero.
    """
    prepared = _prepare_rows(rows, return_field=return_field)
    selected_styles = _selected_style_factors(prepared, style_factors)
    regression_rows = [row for row in prepared if all(row["styles"].get(factor) is not None for factor in selected_styles)]
    if len(regression_rows) < 3:
        raise ValueError("not enough valid rows for cross-section factor regression")

    industries = sorted({row["industry_code"] for row in regression_rows if row.get("industry_code")})
    omitted_industry = industries[-1] if len(industries) > 1 else (industries[0] if industries else None)
    industry_columns = [industry for industry in industries if industry != omitted_industry]
    raw_names = ["country"] + [f"industry:{industry}" for industry in industry_columns] + [f"style:{factor}" for factor in selected_styles]

    x_rows: list[list[float]] = []
    y_values: list[float] = []
    row_weights: list[float] = []
    for row in regression_rows:
        x = [1.0]
        x.extend(1.0 if row["industry_code"] == industry else 0.0 for industry in industry_columns)
        x.extend(float(row["styles"][factor]) for factor in selected_styles)
        x_rows.append(x)
        y_values.append(float(row["return"]))
        # WLS objective uses sqrt(mcap) as the observation weight; the linear
        # system is premultiplied by sqrt(weight).
        row_weights.append(math.sqrt(float(row["mcap"])))

    x = np.asarray(x_rows, dtype=float)
    y = np.asarray(y_values, dtype=float)
    weights = np.asarray(row_weights, dtype=float)
    sqrt_weights = np.sqrt(weights)
    xw = x * sqrt_weights[:, None]
    yw = y * sqrt_weights
    beta_raw, _, rank, _ = np.linalg.lstsq(xw, yw, rcond=None)
    raw_cov = _coefficient_covariance(xw, yw, beta_raw, rank)

    cap_weights = _industry_cap_weights(regression_rows, industries)
    transform, final_names = _industry_constraint_transform(
        raw_names,
        industries,
        industry_columns,
        selected_styles,
        cap_weights,
        enabled=industry_constraint,
    )
    beta_final = transform @ beta_raw
    cov_final = transform @ raw_cov @ transform.T if raw_cov is not None else None
    beta_by_name = {name: float(value) for name, value in zip(final_names, beta_final)}
    t_stats = _t_stats(beta_final, cov_final, final_names)

    predictions: list[float] = []
    specific_rows: list[dict[str, Any]] = []
    for row in regression_rows:
        predicted = beta_by_name["country"] + beta_by_name.get(f"industry:{row['industry_code']}", 0.0)
        predicted += sum(beta_by_name.get(f"style:{factor}", 0.0) * float(row["styles"][factor]) for factor in selected_styles)
        specific = float(row["return"]) - predicted
        predictions.append(predicted)
        specific_rows.append(
            {
                "ts_code": row["ts_code"],
                "industry_code": row["industry_code"],
                "return": row["return"],
                "predicted_return": predicted,
                "specific_return": specific,
                "mcap": row["mcap"],
                "weight": math.sqrt(float(row["mcap"])),
                "exposure_as_of": row.get("exposure_as_of"),
                "return_as_of": row.get("return_as_of"),
            }
        )

    industry_returns = {industry: beta_by_name.get(f"industry:{industry}", 0.0) for industry in industries}
    style_returns = {factor: beta_by_name.get(f"style:{factor}", 0.0) for factor in selected_styles}
    diagnostics = _diagnostics(
        x=x,
        xw=xw,
        y=y,
        predictions=np.asarray(predictions, dtype=float),
        row_weights=weights,
        rank=int(rank),
        raw_names=raw_names,
        final_names=final_names,
        t_stats=t_stats,
        industry_returns=industry_returns,
        cap_weights=cap_weights,
        specific_rows=specific_rows,
    )
    return {
        "factor_returns": {
            "country": beta_by_name["country"],
            "industries": industry_returns,
            "styles": style_returns,
            "all": beta_by_name,
        },
        "specific_returns": specific_rows,
        "diagnostics": diagnostics,
        "r2": diagnostics["r2"],
        "weighted_r2": diagnostics["weighted_r2"],
        "method": "CNE5 RM-3 cross-section WLS: t-1 exposures to t returns, sqrt(mcap) weights, cap-weighted zero-sum industry constraint",
    }


def _combined_row(
    exposure_row: dict[str, Any],
    return_row: dict[str, Any],
    *,
    exposure_as_of: Any,
    return_as_of: Any,
    return_field: str,
) -> dict[str, Any]:
    return {
        "ts_code": str(return_row.get("ts_code") or exposure_row.get("ts_code") or "").upper(),
        "industry_code": exposure_row.get("industry_code") or return_row.get("industry_code"),
        "mcap": exposure_row.get("mcap") or return_row.get("mcap"),
        "exposures": dict(exposure_row.get("exposures") or {}),
        return_field: return_row.get(return_field),
        "exposure_as_of": exposure_as_of,
        "return_as_of": return_as_of,
    }


def _prepare_rows(rows: list[dict[str, Any]], *, return_field: str) -> list[dict[str, Any]]:
    prepared: list[dict[str, Any]] = []
    for row in rows:
        code = str(row.get("ts_code") or "").upper()
        ret = to_float(row.get(return_field))
        mcap = to_float(row.get("mcap") or row.get("total_mv"))
        industry = row.get("industry_code")
        exposures = row.get("exposures") if isinstance(row.get("exposures"), dict) else row
        styles = {factor: to_float(exposures.get(factor)) for factor in STYLE_FACTORS}
        if not code or ret is None or mcap is None or mcap <= 0 or not industry:
            continue
        prepared.append(
            {
                "ts_code": code,
                "return": ret,
                "mcap": mcap,
                "industry_code": str(industry),
                "styles": styles,
                "exposure_as_of": row.get("exposure_as_of"),
                "return_as_of": row.get("return_as_of"),
            }
        )
    return prepared


def _selected_style_factors(rows: list[dict[str, Any]], style_factors: tuple[str, ...] | list[str] | None) -> list[str]:
    requested = list(style_factors) if style_factors is not None else list(STYLE_FACTORS)
    selected: list[str] = []
    min_count = max(3, int(len(rows) * 0.6))
    for factor in requested:
        values = [row["styles"].get(factor) for row in rows if row["styles"].get(factor) is not None]
        if style_factors is None and len(values) < min_count:
            continue
        if len(values) < 2 or _std(values) in (None, 0):
            continue
        selected.append(factor)
    return selected


def _industry_cap_weights(rows: list[dict[str, Any]], industries: list[str]) -> dict[str, float]:
    caps = {industry: 0.0 for industry in industries}
    for row in rows:
        caps[row["industry_code"]] = caps.get(row["industry_code"], 0.0) + float(row["mcap"])
    total = sum(caps.values())
    if total <= 0:
        return {industry: 1.0 / len(caps) for industry in caps} if caps else {}
    return {industry: cap / total for industry, cap in caps.items()}


def _industry_constraint_transform(
    raw_names: list[str],
    industries: list[str],
    industry_columns: list[str],
    style_factors: list[str],
    cap_weights: dict[str, float],
    *,
    enabled: bool,
) -> tuple[np.ndarray, list[str]]:
    final_names = ["country"] + [f"industry:{industry}" for industry in industries] + [f"style:{factor}" for factor in style_factors]
    raw_index = {name: idx for idx, name in enumerate(raw_names)}
    transform = np.zeros((len(final_names), len(raw_names)), dtype=float)
    transform[0, raw_index["country"]] = 1.0
    if not enabled:
        for industry in industries:
            raw_name = f"industry:{industry}"
            if raw_name in raw_index:
                transform[final_names.index(raw_name), raw_index[raw_name]] = 1.0
        for factor in style_factors:
            transform[final_names.index(f"style:{factor}"), raw_index[f"style:{factor}"]] = 1.0
        return transform, final_names

    for industry in industry_columns:
        transform[0, raw_index[f"industry:{industry}"]] += cap_weights.get(industry, 0.0)
    for industry in industries:
        row_idx = final_names.index(f"industry:{industry}")
        raw_name = f"industry:{industry}"
        if raw_name in raw_index:
            transform[row_idx, raw_index[raw_name]] = 1.0
        for weighted_industry in industry_columns:
            transform[row_idx, raw_index[f"industry:{weighted_industry}"]] -= cap_weights.get(weighted_industry, 0.0)
    for factor in style_factors:
        transform[final_names.index(f"style:{factor}"), raw_index[f"style:{factor}"]] = 1.0
    return transform, final_names


def _coefficient_covariance(xw: np.ndarray, yw: np.ndarray, beta: np.ndarray, rank: int) -> np.ndarray | None:
    residual = yw - xw @ beta
    dof = len(yw) - rank
    if dof <= 0:
        return None
    sigma2 = float((residual @ residual) / dof)
    return np.linalg.pinv(xw.T @ xw) * sigma2


def _t_stats(beta: np.ndarray, covariance: np.ndarray | None, names: list[str]) -> dict[str, float | None]:
    if covariance is None:
        return {name: None for name in names}
    stats: dict[str, float | None] = {}
    for idx, name in enumerate(names):
        variance = float(covariance[idx, idx])
        if variance <= 0 or not math.isfinite(variance):
            stats[name] = None
            continue
        stats[name] = float(beta[idx] / math.sqrt(variance))
    return stats


def _diagnostics(
    *,
    x: np.ndarray,
    xw: np.ndarray,
    y: np.ndarray,
    predictions: np.ndarray,
    row_weights: np.ndarray,
    rank: int,
    raw_names: list[str],
    final_names: list[str],
    t_stats: dict[str, float | None],
    industry_returns: dict[str, float],
    cap_weights: dict[str, float],
    specific_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    residual = y - predictions
    weighted_mean_y = float(np.average(y, weights=row_weights))
    simple_mean_y = float(np.mean(y))
    weighted_sst = float(np.sum(row_weights * (y - weighted_mean_y) ** 2))
    weighted_sse = float(np.sum(row_weights * residual**2))
    simple_sst = float(np.sum((y - simple_mean_y) ** 2))
    simple_sse = float(np.sum(residual**2))
    industry_weighted_sum = sum(industry_returns.get(industry, 0.0) * cap_weights.get(industry, 0.0) for industry in cap_weights)
    return {
        "n_obs": int(len(y)),
        "n_factors": int(len(final_names)),
        "rank": rank,
        "raw_factor_names": raw_names,
        "factor_names": final_names,
        "r2": _r2(simple_sse, simple_sst),
        "weighted_r2": _r2(weighted_sse, weighted_sst),
        "t_stats": t_stats,
        "condition_number": _condition_number(xw),
        "max_abs_factor_correlation": _max_abs_correlation(x),
        "industry_weighted_sum": float(industry_weighted_sum),
        "specific_return_mean": float(np.mean(residual)),
        "specific_return_weighted_mean": float(np.average(residual, weights=row_weights)),
        "weight_method": "sqrt_mcap_wls",
        "industry_constraint": "cap_weighted_sum_zero",
        "specific_return_count": len(specific_rows),
    }


def _r2(sse: float, sst: float) -> float | None:
    if sst <= 0:
        return 1.0 if sse <= 1e-18 else None
    return float(1.0 - sse / sst)


def _condition_number(x: np.ndarray) -> float | None:
    try:
        value = float(np.linalg.cond(x))
    except np.linalg.LinAlgError:
        return None
    return value if math.isfinite(value) else None


def _max_abs_correlation(x: np.ndarray) -> float | None:
    if x.shape[1] <= 2:
        return None
    cols = x[:, 1:]
    if cols.shape[1] < 2:
        return None
    corr = np.corrcoef(cols, rowvar=False)
    if corr.ndim != 2:
        return None
    mask = ~np.eye(corr.shape[0], dtype=bool)
    values = np.abs(corr[mask])
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return None
    return float(np.max(finite))


def _std(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    variance = sum((value - mean) ** 2 for value in values) / len(values)
    return math.sqrt(variance)
