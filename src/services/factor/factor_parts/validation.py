"""因子有效性验证 + 风险中性化（GFS-R3 拆分，逐字搬自 factor_service）。

原拟按「中性化 vs 验证明细」二拆,但二者双向耦合(detail→_neutralized_validation_rows/
_attach_risk_model_exposures/_neutralization_config_summary/_quantile_return_means,
neutralization→_validation_rows),`from X import *` 无法无环二拆 → 退保单一 part。
非快照热路径(离线因子验证/回填)。
"""
from __future__ import annotations

from typing import Callable

from src.services.factor.factor_parts.common import *  # noqa: F401,F403
from src.services.factor.factor_parts.primitives import *  # noqa: F401,F403
from src.services.factor.factor_parts.stats import *  # noqa: F401,F403
from src.services.factor.factor_validation_identity import (
    CANONICAL_FACTOR_VALIDATION_QUERY_VERSION,
    canonical_factor_validation_cache_key,
)

def _legacy_layered_neutralized_validation_rows(
    group: list[dict[str, Any]],
    *,
    factor: str,
) -> tuple[list[dict[str, float]], dict[str, int]]:
    """Legacy QC-3 layered neutralization retained for A/B evidence."""
    skipped = {
        "missing_industry_or_market_cap": 0,
        "small_cell": 0,
        "zero_variance_cell": 0,
        "invalid_value": 0,
    }
    prepared: list[dict[str, Any]] = []
    market_returns: list[float] = []
    for row in group:
        signal = _to_float(row.get("signal"))
        ret = _to_float(row.get("fwd_return"))
        if signal is None or ret is None:
            skipped["invalid_value"] += 1
            continue
        market_returns.append(ret)
        prepared.append({**row, "signal": signal, "fwd_return": ret})
    if len(prepared) < 2 or not market_returns:
        return [], skipped

    market_mean = mean(market_returns)
    signal_zscores = _winsorized_zscores([float(row["signal"]) for row in prepared])
    if signal_zscores is None:
        skipped["invalid_value"] += len(prepared)
        return [], skipped

    for row, zscore in zip(prepared, signal_zscores):
        row["preprocessed_signal"] = zscore
        row["excess_return"] = float(row["fwd_return"]) - market_mean

    if factor in NEUTRALIZATION_EXEMPT_FACTORS:
        return [
            {
                "ts_code": str(row.get("ts_code") or ""),
                "neutralized_signal": float(row["preprocessed_signal"]),
                "excess_return": float(row["excess_return"]),
            }
            for row in prepared
        ], skipped

    caps = [_to_float(row.get("total_mv")) for row in prepared]
    valid_caps = [cap for cap in caps if cap is not None]
    cutoffs = [
        cutoff
        for cutoff in (
            _percentile(valid_caps, 1 / NEUTRALIZATION_CAP_BINS),
            _percentile(valid_caps, 2 / NEUTRALIZATION_CAP_BINS),
            _percentile(valid_caps, 3 / NEUTRALIZATION_CAP_BINS),
            _percentile(valid_caps, 4 / NEUTRALIZATION_CAP_BINS),
        )
        if cutoff is not None
    ]
    cells: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for row in prepared:
        industry = str(row.get("industry") or "").strip()
        total_mv = _to_float(row.get("total_mv"))
        if not industry or total_mv is None or not cutoffs:
            skipped["missing_industry_or_market_cap"] += 1
            continue
        bucket = _market_cap_bucket(total_mv, cutoffs)
        cells.setdefault((industry, bucket), []).append(row)

    neutralized: list[dict[str, float]] = []
    for rows in cells.values():
        if len(rows) < NEUTRALIZATION_MIN_CELL_SAMPLES:
            skipped["small_cell"] += len(rows)
            continue
        cell_zscores = _zscore([float(row["preprocessed_signal"]) for row in rows])
        if cell_zscores is None:
            skipped["zero_variance_cell"] += len(rows)
            continue
        for row, zscore in zip(rows, cell_zscores):
            neutralized.append(
                {
                    "ts_code": str(row.get("ts_code") or ""),
                    "neutralized_signal": zscore,
                    "excess_return": float(row["excess_return"]),
                }
            )
    return neutralized, skipped


def _neutralized_validation_rows(
    group: list[dict[str, Any]],
    *,
    factor: str,
    neutralize_preset: str = "full",
    neutralize_factors: list[str] | tuple[str, ...] | None = None,
) -> tuple[list[dict[str, float]], dict[str, int], dict[str, Any]]:
    skipped = {
        "missing_industry_or_market_cap": 0,
        "small_cell": 0,
        "zero_variance_cell": 0,
        "invalid_value": 0,
        "missing_risk_exposure": 0,
        "not_enough_complete_risk_rows": 0,
    }
    prepared, invalid = _prepared_validation_group(group)
    skipped["invalid_value"] += invalid
    if len(prepared) < 2:
        return [], skipped, {"method": "risk_model_regression_neutralization"}

    factor_selection = _risk_model_factor_names(
        prepared,
        neutralize_preset=neutralize_preset,
        neutralize_factors=neutralize_factors,
    )
    factor_names = factor_selection["factor_names"]
    all_factor_names = factor_selection["all_factor_names"]
    industries = factor_selection["industries"]
    risk_rows: list[dict[str, Any]] = []
    missing_risk_exposure = 0
    for row in prepared:
        exposures = _risk_model_exposure_vector(row, factor_names=all_factor_names, industries=industries)
        if exposures is None:
            missing_risk_exposure += 1
            continue
        risk_rows.append(
            {
                "ts_code": str(row.get("ts_code") or ""),
                "mcap": row.get("total_mv"),
                "signal": row["preprocessed_signal"],
                "exposures": exposures,
                "excess_return": row["excess_return"],
            }
        )
    skipped["missing_risk_exposure"] += missing_risk_exposure
    if len(risk_rows) <= len(factor_names):
        skipped["not_enough_complete_risk_rows"] += len(risk_rows)
        return [], skipped, {
            "method": "risk_model_regression_neutralization",
            "factor_names": factor_names,
            "factor_selection": factor_selection,
            "n_complete": len(risk_rows),
        }

    try:
        result = neutralize_signal_by_risk_exposures(risk_rows, factor_names=factor_names)
    except ValueError:
        skipped["not_enough_complete_risk_rows"] += len(risk_rows)
        return [], skipped, {
            "method": "risk_model_regression_neutralization",
            "factor_names": factor_names,
            "factor_selection": factor_selection,
            "n_complete": len(risk_rows),
        }
    excess_by_code = {str(row.get("ts_code") or ""): float(row["excess_return"]) for row in risk_rows}
    neutralized = [
        {
            "ts_code": str(row.get("ts_code") or ""),
            "neutralized_signal": float(row["neutralized_signal"]),
            "excess_return": excess_by_code[str(row.get("ts_code") or "")],
        }
        for row in result["rows"]
    ]
    used_codes = {row["ts_code"] for row in neutralized}
    common_prepared = [row for row in prepared if str(row.get("ts_code") or "") in used_codes]
    legacy_rows, _ = _legacy_layered_neutralized_validation_rows(common_prepared, factor=factor)
    risk_all_residual_exposure = _residual_factor_exposure_for_rows(
        common_prepared,
        neutralized_rows=neutralized,
        factor_names=all_factor_names,
        industries=industries,
    )
    diagnostics = {
        "method": "risk_model_regression_neutralization",
        "preset": factor_selection["preset"],
        "selected_style_factors": factor_selection["style_factors"],
        "retained_style_factors": factor_selection["retained_style_factors"],
        "factor_names": factor_names,
        "all_factor_names": all_factor_names,
        "n_complete": len(risk_rows),
        "risk_residual_factor_exposure": risk_all_residual_exposure,
        "risk_selected_residual_max_abs_exposure": _max_abs_for_keys(risk_all_residual_exposure, factor_names),
        "risk_retained_residual_max_abs_exposure": _max_abs_for_keys(risk_all_residual_exposure, factor_selection["retained_factor_names"]),
        "legacy_residual_factor_exposure": _residual_factor_exposure_for_rows(
            common_prepared,
            neutralized_rows=legacy_rows,
            factor_names=all_factor_names,
            industries=industries,
        ),
    }
    diagnostics["legacy_residual_max_abs_exposure"] = _max_abs_map_value(diagnostics["legacy_residual_factor_exposure"])
    return neutralized, skipped, diagnostics


def _prepared_validation_group(group: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    prepared: list[dict[str, Any]] = []
    market_returns: list[float] = []
    invalid = 0
    for row in group:
        signal = _to_float(row.get("signal"))
        ret = _to_float(row.get("fwd_return"))
        if signal is None or ret is None:
            invalid += 1
            continue
        market_returns.append(ret)
        prepared.append({**row, "signal": signal, "fwd_return": ret})
    if len(prepared) < 2 or not market_returns:
        return [], invalid
    market_mean = mean(market_returns)
    signal_zscores = _winsorized_zscores([float(row["signal"]) for row in prepared])
    if signal_zscores is None:
        return [], invalid + len(prepared)
    for row, zscore in zip(prepared, signal_zscores):
        row["preprocessed_signal"] = zscore
        row["excess_return"] = float(row["fwd_return"]) - market_mean
    return prepared, invalid


def _risk_model_factor_names(
    rows: list[dict[str, Any]],
    *,
    neutralize_preset: str,
    neutralize_factors: list[str] | tuple[str, ...] | None,
) -> dict[str, Any]:
    industries = sorted({str(row.get("industry") or "").strip() for row in rows if str(row.get("industry") or "").strip()})
    selection = risk_model_neutralization_factor_names(
        industries=industries,
        preset=neutralize_preset,
        style_factors=neutralize_factors,
    )
    all_factor_names = ["country"] + [f"industry:{industry}" for industry in industries] + [
        f"style:{factor}" for factor in risk_cfg.RISK_MODEL_CNE5_STYLE_FACTORS
    ]
    return {
        **selection,
        "industries": industries,
        "all_factor_names": all_factor_names,
        "retained_factor_names": [f"style:{factor}" for factor in selection["retained_style_factors"]],
    }


def _neutralization_config_summary(
    *,
    neutralize_preset: str,
    neutralize_factors: list[str] | tuple[str, ...] | None,
) -> dict[str, Any]:
    selection = risk_model_neutralization_factor_names(
        industries=(),
        preset=neutralize_preset,
        style_factors=neutralize_factors,
    )
    return {
        "preset": selection["preset"],
        "selected_style_factors": selection["style_factors"],
        "retained_style_factors": selection["retained_style_factors"],
        "always_included": selection["always_included"],
    }


def _risk_model_exposure_vector(row: dict[str, Any], *, factor_names: list[str], industries: list[str]) -> dict[str, float] | None:
    raw = row.get("risk_exposures") if isinstance(row.get("risk_exposures"), dict) else row.get("exposures")
    style_source = raw if isinstance(raw, dict) else {}
    industry = str(row.get("industry") or "").strip()
    total_mv = _to_float(row.get("total_mv"))
    if not industry or total_mv is None or total_mv <= 0:
        return None
    exposures: dict[str, float] = {"country": 1.0}
    for item in industries:
        exposures[f"industry:{item}"] = 1.0 if item == industry else 0.0
    for factor in risk_cfg.RISK_MODEL_CNE5_STYLE_FACTORS:
        value = _to_float(style_source.get(f"style:{factor}") if f"style:{factor}" in style_source else style_source.get(factor))
        if value is None:
            return None
        exposures[f"style:{factor}"] = float(value)
    if any(name not in exposures for name in factor_names):
        return None
    return exposures


def _residual_factor_exposure_for_rows(
    rows: list[dict[str, Any]],
    *,
    neutralized_rows: list[dict[str, float]],
    factor_names: list[str],
    industries: list[str],
) -> dict[str, float]:
    signal_by_code = {str(row.get("ts_code") or ""): _to_float(row.get("neutralized_signal")) for row in neutralized_rows}
    weighted_sum = {factor: 0.0 for factor in factor_names}
    total_weight = 0.0
    for row in rows:
        code = str(row.get("ts_code") or "")
        signal = signal_by_code.get(code)
        if signal is None:
            continue
        weight = _to_float(row.get("total_mv"))
        exposures = _risk_model_exposure_vector(row, factor_names=factor_names, industries=industries)
        if weight is None or weight <= 0 or exposures is None:
            continue
        total_weight += weight
        for factor in factor_names:
            weighted_sum[factor] += weight * signal * exposures[factor]
    if total_weight <= 0:
        return {}
    return {factor: value / total_weight for factor, value in weighted_sum.items()}


def _max_abs_map_value(values: dict[str, float]) -> float | None:
    finite = [abs(float(value)) for value in values.values() if value is not None and math.isfinite(float(value))]
    return max(finite) if finite else None


def _max_abs_for_keys(values: dict[str, float], keys: list[str] | tuple[str, ...]) -> float | None:
    selected = {key: values[key] for key in keys if key in values}
    return _max_abs_map_value(selected)


def _quantile_return_means(rows: list[dict[str, float]], quantiles: int) -> list[float | None]:
    if not rows:
        return []
    bucket_count = max(2, int(quantiles))
    means: list[float | None] = []
    for index in range(bucket_count):
        start = math.floor(index * len(rows) / bucket_count)
        end = math.floor((index + 1) * len(rows) / bucket_count)
        bucket = rows[start:end]
        means.append(mean([float(row["excess_return"]) for row in bucket]) if bucket else None)
    return means


def _summarize_validation_detail(
    *,
    factor: str,
    cleaned: list[dict[str, Any]],
    quantiles: int,
    min_samples_per_date: int,
    neutralize_preset: str = "full",
    neutralize_factors: list[str] | tuple[str, ...] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    by_date: dict[str, list[dict[str, Any]]] = {}
    for row in cleaned:
        by_date.setdefault(str(row.get("trade_date"))[:10], []).append(row)

    daily: list[dict[str, Any]] = []
    rank_ics: list[float] = []
    raw_rank_ics: list[float] = []
    spreads: list[float] = []
    top_returns: list[float] = []
    bottom_returns: list[float] = []
    quantile_history: list[list[float | None]] = []
    skipped_totals = {
        "missing_industry_or_market_cap": 0,
        "small_cell": 0,
        "zero_variance_cell": 0,
        "invalid_value": 0,
        "missing_risk_exposure": 0,
        "not_enough_complete_risk_rows": 0,
    }
    neutralized_samples = 0
    residual_exposure_checks: list[dict[str, Any]] = []

    for trade_date, group in sorted(by_date.items()):
        if len(group) < min_samples_per_date:
            continue
        raw_signals = [float(row["signal"]) for row in group]
        raw_returns = [float(row["fwd_return"]) for row in group]
        raw_ic = _pearson(raw_signals, raw_returns)
        raw_rank_ic = _pearson(_rank(raw_signals), _rank(raw_returns))
        if raw_rank_ic is not None:
            raw_rank_ics.append(raw_rank_ic)

        neutralized, skipped, neutralization_diagnostics = _neutralized_validation_rows(
            group,
            factor=factor,
            neutralize_preset=neutralize_preset,
            neutralize_factors=neutralize_factors,
        )
        for key, value in skipped.items():
            skipped_totals[key] = skipped_totals.get(key, 0) + value
        if neutralization_diagnostics.get("risk_selected_residual_max_abs_exposure") is not None:
            residual_exposure_checks.append(
                {
                    "trade_date": trade_date,
                    "risk_selected_max_abs": neutralization_diagnostics.get("risk_selected_residual_max_abs_exposure"),
                    "risk_retained_max_abs": neutralization_diagnostics.get("risk_retained_residual_max_abs_exposure"),
                    "legacy_max_abs": neutralization_diagnostics.get("legacy_residual_max_abs_exposure"),
                }
            )

        ic = None
        rank_ic = None
        top_mean = None
        bottom_mean = None
        spread = None
        quantile_means: list[float | None] = []
        if len(neutralized) >= min_samples_per_date:
            neutralized_samples += len(neutralized)
            signals = [float(row["neutralized_signal"]) for row in neutralized]
            returns = [float(row["excess_return"]) for row in neutralized]
            ic = _pearson(signals, returns)
            rank_ic = _pearson(_rank(signals), _rank(returns))
            if rank_ic is not None:
                rank_ics.append(rank_ic)
            ordered = sorted(neutralized, key=lambda row: row["neutralized_signal"], reverse=True)
            quantile_means = _quantile_return_means(ordered, 5)
            quantile_history.append(quantile_means)
            top_mean = quantile_means[0] if quantile_means else None
            bottom_mean = quantile_means[-1] if quantile_means else None
            if top_mean is not None:
                top_returns.append(top_mean)
            if bottom_mean is not None:
                bottom_returns.append(bottom_mean)
            if top_mean is not None and bottom_mean is not None:
                spread = top_mean - bottom_mean
                spreads.append(spread)

        daily.append(
            {
                "trade_date": trade_date,
                "samples": len(group),
                "neutralized_samples": len(neutralized),
                "ic": _round(ic, 6),
                "rank_ic": _round(rank_ic, 6),
                "raw_ic": _round(raw_ic, 6),
                "raw_rank_ic": _round(raw_rank_ic, 6),
                "top_return": _round(top_mean, 6),
                "bottom_return": _round(bottom_mean, 6),
                "spread": _round(spread, 6),
                "quantile_returns": [_round(value, 6) for value in quantile_means],
                "skipped": skipped,
                "neutralization_diagnostics": {
                    "method": neutralization_diagnostics.get("method"),
                    "preset": neutralization_diagnostics.get("preset"),
                    "factor_count": len(neutralization_diagnostics.get("factor_names") or []),
                    "n_complete": neutralization_diagnostics.get("n_complete"),
                    "risk_selected_residual_max_abs_exposure": _round(
                        neutralization_diagnostics.get("risk_selected_residual_max_abs_exposure"), 12
                    ),
                    "risk_retained_residual_max_abs_exposure": _round(
                        neutralization_diagnostics.get("risk_retained_residual_max_abs_exposure"), 12
                    ),
                    "legacy_residual_max_abs_exposure": _round(neutralization_diagnostics.get("legacy_residual_max_abs_exposure"), 12),
                },
            }
        )

    top_avg = mean(top_returns) if top_returns else None
    bottom_avg = mean(bottom_returns) if bottom_returns else None
    quantile_averages: list[float | None] = []
    for index in range(5):
        values = [row[index] for row in quantile_history if len(row) > index and row[index] is not None]
        quantile_averages.append(mean(values) if values else None)
    monotonic_steps = 0
    comparable_steps = 0
    for left, right in zip(quantile_averages, quantile_averages[1:]):
        if left is None or right is None:
            continue
        comparable_steps += 1
        if left >= right:
            monotonic_steps += 1
    monotonicity_score = monotonic_steps / comparable_steps if comparable_steps else None
    neutralization_config = _neutralization_config_summary(
        neutralize_preset=neutralize_preset,
        neutralize_factors=neutralize_factors,
    )

    summary = {
        "mean_rank_ic": _round(mean(rank_ics), 6) if rank_ics else None,
        "raw_mean_rank_ic": _round(mean(raw_rank_ics), 6) if raw_rank_ics else None,
        "neutralized_vs_raw_rank_ic_delta": (
            _round(mean(rank_ics) - mean(raw_rank_ics), 6) if rank_ics and raw_rank_ics else None
        ),
        "positive_rank_ic_ratio": _round(sum(1 for value in rank_ics if value > 0) / len(rank_ics), 4) if rank_ics else None,
        "icir": _round(_icir(rank_ics), 6),
        "rank_ic_t_stat": _round(_t_stat(rank_ics), 6),
        "rank_ic_half_life_days": _round(_rank_ic_half_life(rank_ics), 4),
        "mean_spread": _round(mean(spreads), 6) if spreads else None,
        "top_mean_return": _round(top_avg, 6),
        "bottom_mean_return": _round(bottom_avg, 6),
        "top_beats_bottom_ratio": (
            _round(sum(1 for t, b in zip(top_returns, bottom_returns) if t > b) / len(top_returns), 4)
            if top_returns
            else None
        ),
        "quantile_mean_returns": [_round(value, 6) for value in quantile_averages],
        "quantile_monotonicity_score": _round(monotonicity_score, 4),
    }
    coverage = {
        "neutralization": {
            "method": "winsorize_1_99_zscore_then_cap_weighted_risk_model_exposure_regression",
            "preset": neutralization_config["preset"],
            "supersedes": "QC-3 industry_x_market_cap_5bin_cell_zscore",
            "market_excess_return": "fwd_return_minus_same_day_market_mean",
            "risk_model_exposures": "country + same-day industry dummy + 10 style exposures from factor_exposures",
            "selected_style_factors": neutralization_config["selected_style_factors"],
            "retained_style_factors": neutralization_config["retained_style_factors"],
            "always_included": neutralization_config["always_included"],
            "weight_method": "market_cap",
            "pit_alignment": "same-day signal t neutralized by same-day exposure t",
            "missing_exposure_policy": "exclude_from_neutralized_ranking_and_mark_missing; do not keep raw signal or fill defaults",
            "beta_identification_warning": "country plus full industry dummies are collinear; beta is not an identified factor loading and must not be displayed or consumed",
            "legacy_ab_method": "winsorize_1_99_zscore_then_industry_x_market_cap_5bin_cell_zscore",
            "legacy_market_cap_bins": NEUTRALIZATION_CAP_BINS,
            "legacy_min_cell_samples": NEUTRALIZATION_MIN_CELL_SAMPLES,
            "neutralized_samples": neutralized_samples,
            "skipped": skipped_totals,
            "residual_exposure_check": {
                "dates": len(residual_exposure_checks),
                "risk_selected_max_abs": _round(max((float(row["risk_selected_max_abs"]) for row in residual_exposure_checks), default=0.0), 12),
                "risk_retained_max_abs": _round(
                    max(
                        (
                            float(row["risk_retained_max_abs"])
                            for row in residual_exposure_checks
                            if row.get("risk_retained_max_abs") is not None
                        ),
                        default=0.0,
                    ),
                    12,
                ),
                "legacy_max_abs": _round(max((float(row["legacy_max_abs"]) for row in residual_exposure_checks if row.get("legacy_max_abs") is not None), default=0.0), 12),
                "sample": residual_exposure_checks[:5],
            },
        }
    }
    return daily, summary, coverage


def _validation_rows(
    factor: str,
    horizon_days: int,
    window_days: int,
    sample_limit: int,
    *,
    statement_timeout: str = "20s",
) -> list[dict[str, Any]]:
    spec = VALIDATION_FACTORS[factor]
    # No except→[] here (DE-FABRICATION, folded from ca15b3d): a statement timeout / SQL error must
    # surface, not be silently masked as an empty "success" — the old swallow made the off-peak
    # refresh report ``refreshed=0, errors=[]`` while the cache stayed cold. Now it propagates so the
    # caller (refresh) records a truthful error and ``refreshed`` reflects reality.
    return _TIMESCALE_STORE.validation_rows(
        source=str(spec["source"]),
        column=spec.get("column"),
        lookback=spec.get("lookback"),
        horizon_days=horizon_days,
        window_days=window_days,
        sample_limit=sample_limit,
        statement_timeout=statement_timeout,
    )


def _attach_risk_model_exposures(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    dates = sorted({value for row in rows for value in [_date_value(row.get("trade_date"))] if value is not None})
    codes = sorted({str(row.get("ts_code") or "").upper() for row in rows if row.get("ts_code")})
    if not dates or not codes:
        return rows
    try:
        exposure_rows = risk_model_repository.factor_exposures_for_dates(
            dates=dates,
            ts_codes=codes,
            factors=list(risk_cfg.RISK_MODEL_CNE5_STYLE_FACTORS),
        )
    except (RuntimeError, SQLAlchemyError, ValueError):
        return rows
    exposures_by_key: dict[tuple[date, str], dict[str, float]] = {}
    for exposure in exposure_rows:
        trade_date = _date_value(exposure.get("trade_date"))
        code = str(exposure.get("ts_code") or "").upper()
        factor = str(exposure.get("factor") or "")
        value = _to_float(exposure.get("value"))
        if trade_date is None or not code or not factor or value is None:
            continue
        exposures_by_key.setdefault((trade_date, code), {})[factor] = value
    enriched: list[dict[str, Any]] = []
    for row in rows:
        trade_date = _date_value(row.get("trade_date"))
        code = str(row.get("ts_code") or "").upper()
        risk_exposures = exposures_by_key.get((trade_date, code))
        if risk_exposures:
            enriched.append({**row, "risk_exposures": risk_exposures})
        else:
            enriched.append(row)
    return enriched


def _validation_daily_stats(
    factor: str,
    horizon_days: int,
    window_days: int,
    quantiles: int,
    min_samples_per_date: int,
) -> list[dict[str, Any]]:
    spec = VALIDATION_FACTORS[factor]
    return _TIMESCALE_STORE.validation_daily_stats(
        source=str(spec["source"]),
        column=spec.get("column"),
        lookback=spec.get("lookback"),
        horizon_days=horizon_days,
        window_days=window_days,
        quantiles=quantiles,
        min_samples_per_date=min_samples_per_date,
        higher_is_better=bool(spec.get("higher_is_better")),
    )


def validate_factor(
    *,
    factor: str,
    horizon_days: int = 20,
    window_days: int = 365,
    quantiles: int = 5,
    min_samples_per_date: int = 20,
    sample_limit: int = 120000,
    neutralize_preset: str = "full",
    neutralize_factors: list[str] | tuple[str, ...] | None = None,
    statement_timeout: str = "20s",
    checkpoint: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Validate one factor with IC / RankIC / group return spread.

    ``statement_timeout`` bounds the detail-row pull (folded from ca15b3d). Request-path callers
    keep the protective ``20s``; the off-peak refresh passes a longer bound so validation completes.
    """
    if factor not in VALIDATION_FACTORS:
        raise ValueError(f"unsupported factor: {factor}")
    spec = VALIDATION_FACTORS[factor]
    aggregate_error: str | None = None
    # QC-3 requires industry/market-cap detail rows; legacy aggregate cache rows
    # do not carry the neutralization dimensions, so they are no longer a
    # primary source for validate_factor.
    rows = _validation_rows(factor, horizon_days, window_days, sample_limit, statement_timeout=statement_timeout)
    higher_is_better = bool(spec.get("higher_is_better"))

    cleaned: list[dict[str, Any]] = []
    for row in rows:
        value = _to_float(row.get("factor_value"))
        ret = _to_float(row.get("fwd_return"))
        if value is None or ret is None:
            continue
        signal = value if higher_is_better else -value
        cleaned.append({**row, "signal": signal, "fwd_return": ret})
    cleaned = _attach_risk_model_exposures(cleaned)

    daily, summary, coverage_extra = _summarize_validation_detail(
        factor=factor,
        cleaned=cleaned,
        quantiles=quantiles,
        min_samples_per_date=min_samples_per_date,
        neutralize_preset=neutralize_preset,
        neutralize_factors=neutralize_factors,
    )
    latest_date = _TIMESCALE_STORE.latest_synced_market_date()
    if latest_date and daily:
        if checkpoint is not None:
            checkpoint("research_snapshot.factor_validation.before_stats_persist")
        try:
            _TIMESCALE_STORE.upsert_factor_validation_daily_stats(
                factor=canonical_factor_validation_cache_key(factor),
                horizon_days=horizon_days,
                window_days=window_days,
                quantiles=quantiles,
                min_samples_per_date=min_samples_per_date,
                data_latest_date=latest_date,
                rows=daily,
                query_version=CANONICAL_FACTOR_VALIDATION_QUERY_VERSION,
            )
        except (RuntimeError, SQLAlchemyError, ValueError) as exc:
            aggregate_error = str(exc)[:200]
    warning = None
    if len(daily) < 20:
        warning = "有效交易日少于 20 天，结论只适合作快速烟测；请增大 sample_limit 或 window_days 后再做因子取舍。"
    if aggregate_error:
        warning = f"验证缓存回写失败，不影响本次明细口径结果：{aggregate_error}"
    summary["warning"] = warning
    return {
        "factor": factor,
        "spec": spec,
        "horizon_days": horizon_days,
        "window_days": window_days,
        "samples": len(cleaned),
        "dates": len(daily),
        "method": "NEUTRALIZE-001 risk-model neutralized factor evaluation: winsorized z-score, cap-weighted regression against country/industry/style exposures, market-excess returns, RankIC/ICIR/t-stat/half-life plus quintile spread",
        "query_mode": "python_detail_risk_model_neutralization",
        "query_version": CANONICAL_FACTOR_VALIDATION_QUERY_VERSION,
        "coverage": {
            "sample_policy": "bounded_detail_rows",
            "sample_limit": sample_limit,
            "aggregate_error": aggregate_error,
            **coverage_extra,
        },
        "summary": summary,
        "daily": daily[-120:],
    }


def list_validation_factors() -> dict[str, Any]:
    return {"factors": VALIDATION_FACTORS}



__all__ = [
    "_legacy_layered_neutralized_validation_rows", "_neutralized_validation_rows",
    "_prepared_validation_group", "_risk_model_factor_names", "_neutralization_config_summary",
    "_risk_model_exposure_vector", "_residual_factor_exposure_for_rows", "_max_abs_map_value",
    "_max_abs_for_keys", "_quantile_return_means", "_summarize_validation_detail",
    "_validation_rows", "_attach_risk_model_exposures", "_validation_daily_stats",
    "validate_factor", "list_validation_factors",
]
