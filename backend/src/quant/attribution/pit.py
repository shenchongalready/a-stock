from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Mapping

import numpy as np

from src.config.attribution_config import ATTRIBUTION_LINKING_TOLERANCE
from src.quant.attribution.linking import link_attribution_periods
from src.quant.attribution.single_period import single_period_attribution
from src.quant.portfolio_optimizer.pit_inputs import (
    factor_covariance,
    normalize_constituent_weights,
    style_exposures,
)
from src.repositories import pit_data_repository, risk_model_repository
from src.utils.coercion import to_float


def _group_by_trade_date(rows: list[dict[str, Any]]) -> dict[date, list[dict[str, Any]]]:
    grouped: dict[date, list[dict[str, Any]]] = {}
    for row in rows:
        trade_date = pit_data_repository.date_value(row.get("trade_date"))
        if trade_date is None:
            continue
        grouped.setdefault(trade_date, []).append(row)
    return grouped


def _as_of_target(sorted_dates: list[date], as_of: date) -> date | None:
    """Latest date <= as_of from an ascending list (in-memory replica of MAX(trade_date) <= as_of)."""
    index = bisect_right(sorted_dates, as_of)
    return sorted_dates[index - 1] if index > 0 else None


@dataclass
class _AttributionBatchContext:
    """Range-batched PIT inputs for build_attribution_report (replaces ~9 per-day reads).

    Every accessor returns byte-identical data to the per-day repository call it replaces:
    exact reads (factor_returns/exposures/panel/specific_returns) are sliced to the day;
    as-of reads (factor_covariance/specific_risk) resolve the latest target date <= the
    exposure date in memory (targets法); benchmark slices the constituents interval per day.
    """

    return_dates: list[date]
    _prev_by_date: dict[date, date] = field(default_factory=dict)
    _benchmark_by_date: dict[date, dict[str, float]] = field(default_factory=dict)
    _factor_returns_by_date: dict[date, list[dict[str, Any]]] = field(default_factory=dict)
    _exposures_by_date: dict[date, list[dict[str, Any]]] = field(default_factory=dict)
    _panel_context_by_date: dict[date, dict[str, dict[str, Any]]] = field(default_factory=dict)
    _specific_returns_by_date: dict[date, list[dict[str, Any]]] = field(default_factory=dict)
    _return_panels_by_date: dict[date, dict[str, Any]] = field(default_factory=dict)
    _cov_dates: list[date] = field(default_factory=list)
    _cov_rows_by_date: dict[date, list[dict[str, Any]]] = field(default_factory=dict)
    _sr_dates: list[date] = field(default_factory=list)
    _sr_rows_by_date: dict[date, list[dict[str, Any]]] = field(default_factory=dict)

    @classmethod
    def load(
        cls,
        *,
        start: date,
        end: date,
        holdings_timeline: list[tuple[date, dict[str, float]]],
        benchmark_index_code: str,
    ) -> "_AttributionBatchContext":
        return_dates = list(risk_model_repository.open_trade_dates(start_date=start, end_date=end))
        # previous_trade_date: the first return date's predecessor needs one explicit query
        # (it falls before the range); every later return date's predecessor is the prior open
        # trade date in the range (open_trade_dates returns consecutive sessions).
        prev_by_date: dict[date, date] = {}
        if return_dates:
            first_prev = risk_model_repository.previous_trade_date(return_dates[0])
            if first_prev is not None:
                prev_by_date[return_dates[0]] = first_prev
            for index in range(1, len(return_dates)):
                prev_by_date[return_dates[index]] = return_dates[index - 1]
        exposure_dates = sorted(set(prev_by_date.values()))

        # benchmark: one constituents_between read, sliced + normalized per exposure date
        benchmark_by_date: dict[date, dict[str, float]] = {}
        if exposure_dates:
            constituents = pit_data_repository.constituents_between(
                benchmark_index_code, exposure_dates[0], exposure_dates[-1]
            )
            for exposure_date in exposure_dates:
                active = [row for row in constituents if _constituent_active(row, exposure_date)]
                benchmark_by_date[exposure_date] = normalize_constituent_weights(active)

        # universe = every holdings code across the timeline ∪ every benchmark code
        holdings_codes = {str(item).upper() for _, weights in holdings_timeline for item in weights}
        bench_codes = {item for weights in benchmark_by_date.values() for item in weights}
        union = sorted(holdings_codes | bench_codes)
        union_set = set(union)
        return_panels_by_date = (
            risk_model_repository.load_attribution_return_panels_between(
                previous_by_date=prev_by_date,
                ts_codes=union,
            )
            if union
            else {}
        )
        exposure_lo = exposure_dates[0] if exposure_dates else start
        exposure_hi = exposure_dates[-1] if exposure_dates else end

        factor_returns_by_date = _group_by_trade_date(
            risk_model_repository.factor_returns_between(start_date=start, end_date=end)
        )
        exposures_by_date = (
            _group_by_trade_date(
                risk_model_repository.factor_exposures_between(
                    start_date=exposure_lo, end_date=exposure_hi, ts_codes=union
                )
            )
            if union and exposure_dates
            else {}
        )
        panel_context_by_date: dict[date, dict[str, dict[str, Any]]] = {}
        if exposure_dates:
            for row in risk_model_repository.load_exposure_panel_context_between(
                start_date=exposure_lo,
                end_date=exposure_hi,
                ts_codes=union,
            ):
                trade_date = pit_data_repository.date_value(row.get("trade_date"))
                code = str(row.get("ts_code") or "").upper()
                if trade_date is None or not code or code not in union_set:
                    continue
                panel_context_by_date.setdefault(trade_date, {})[code] = {
                    "mcap": row.get("mcap"),
                    "industry_code": row.get("industry_code"),
                    "industry_name": row.get("industry_name"),
                }
        # The attribution-specific daily_returns helper enforces the legacy continuous-
        # market-session rule and only returns this account/benchmark universe.  Do not
        # replace it with the generic risk-model range loader, whose consumer contract
        # and output breadth differ.
        specific_returns_by_date = (
            _group_by_trade_date(
                risk_model_repository.specific_returns_between(start_date=start, end_date=end, ts_codes=union)
            )
            if union
            else {}
        )

        cov_dates = risk_model_repository.factor_covariance_dates(end_date=end) if exposure_dates else []
        cov_targets = sorted({t for ed in exposure_dates if (t := _as_of_target(cov_dates, ed)) is not None})
        cov_rows_by_date = (
            _group_by_trade_date(risk_model_repository.factor_covariance_for_dates(dates=cov_targets))
            if cov_targets
            else {}
        )
        sr_dates = risk_model_repository.specific_risk_dates(end_date=end) if exposure_dates else []
        sr_targets = sorted({t for ed in exposure_dates if (t := _as_of_target(sr_dates, ed)) is not None})
        sr_rows_by_date = (
            _group_by_trade_date(
                risk_model_repository.specific_risk_for_dates(dates=sr_targets, ts_codes=union)
            )
            if sr_targets and union
            else {}
        )

        return cls(
            return_dates=return_dates,
            _prev_by_date=prev_by_date,
            _benchmark_by_date=benchmark_by_date,
            _factor_returns_by_date=factor_returns_by_date,
            _exposures_by_date=exposures_by_date,
            _panel_context_by_date=panel_context_by_date,
            _specific_returns_by_date=specific_returns_by_date,
            _return_panels_by_date=return_panels_by_date,
            _cov_dates=cov_dates,
            _cov_rows_by_date=cov_rows_by_date,
            _sr_dates=sr_dates,
            _sr_rows_by_date=sr_rows_by_date,
        )

    def previous_trade_date(self, return_date: date) -> date | None:
        return self._prev_by_date.get(return_date)

    def benchmark_for(self, exposure_date: date) -> dict[str, float]:
        return self._benchmark_by_date.get(exposure_date, {})

    def factor_returns_for(self, return_date: date) -> list[dict[str, Any]]:
        return self._factor_returns_by_date.get(return_date, [])

    def factor_exposures_for(self, exposure_date: date, codes: list[str]) -> list[dict[str, Any]]:
        wanted = {str(code).upper() for code in codes}
        return [row for row in self._exposures_by_date.get(exposure_date, []) if str(row.get("ts_code") or "").upper() in wanted]

    def panel_context_for(self, exposure_date: date, codes: list[str]) -> dict[str, dict[str, Any]]:
        day = self._panel_context_by_date.get(exposure_date, {})
        return {code: day[code] for code in codes if code in day}

    def return_panel_for(self, return_date: date) -> dict[str, Any]:
        return self._return_panels_by_date.get(
            return_date,
            {"as_of": return_date.isoformat(), "rows": [], "total_count": 0},
        )

    def specific_returns_for(self, return_date: date, codes: list[str]) -> list[dict[str, Any]]:
        wanted = {str(code).upper() for code in codes}
        return [row for row in self._specific_returns_by_date.get(return_date, []) if str(row.get("ts_code") or "").upper() in wanted]

    def factor_covariance_for(self, exposure_date: date) -> list[dict[str, Any]]:
        target = _as_of_target(self._cov_dates, exposure_date)
        return self._cov_rows_by_date.get(target, []) if target is not None else []

    def specific_risk_for(self, exposure_date: date, codes: list[str]) -> list[dict[str, Any]]:
        target = _as_of_target(self._sr_dates, exposure_date)
        if target is None:
            return []
        wanted = {str(code).upper() for code in codes}
        return [row for row in self._sr_rows_by_date.get(target, []) if str(row.get("ts_code") or "").upper() in wanted]


def _constituent_active(row: Mapping[str, Any], as_of: date) -> bool:
    in_date = pit_data_repository.date_value(row.get("in_date"))
    out_date = pit_data_repository.date_value(row.get("out_date"))
    return in_date is not None and in_date <= as_of and (out_date is None or as_of < out_date)


def build_attribution_report(
    *,
    start_date: date | str,
    end_date: date | str,
    holdings_by_date: Mapping[date | str, Mapping[str, float]],
    benchmark_index_code: str = "000300.SH",
    tolerance: float = ATTRIBUTION_LINKING_TOLERANCE,
    linking_method: str = "carino",
) -> dict[str, Any]:
    """Assemble a PIT factor attribution report from persisted risk-model rows."""
    start = _date_or_raise(start_date, "start_date")
    end = _date_or_raise(end_date, "end_date")
    if end < start:
        raise ValueError("end_date must be >= start_date")
    holdings_timeline = _timeline(holdings_by_date)
    if not holdings_timeline:
        raise ValueError("holdings_by_date is required")

    context = _AttributionBatchContext.load(
        start=start,
        end=end,
        holdings_timeline=holdings_timeline,
        benchmark_index_code=benchmark_index_code,
    )

    missing: dict[str, Any] = {}
    periods: list[dict[str, Any]] = []
    residuals: list[float] = []
    for return_date in context.return_dates:
        exposure_date = context.previous_trade_date(return_date)
        if exposure_date is None:
            _record_missing(missing, "missing_previous_trade_date", return_date.isoformat())
            continue
        holdings = _latest_weights(holdings_timeline, exposure_date)
        if holdings is None:
            _record_missing(missing, "missing_holdings", return_date.isoformat())
            continue
        period = _period_attribution(
            return_date=return_date,
            exposure_date=exposure_date,
            holdings=holdings,
            benchmark_index_code=benchmark_index_code,
            tolerance=tolerance,
            context=context,
        )
        if period["status"] == "ok":
            residual = float(period["attribution"]["residual"]["active"])
            residuals.append(abs(residual))
        else:
            _merge_missing(missing, period.get("missing", {}))
        periods.append(period)

    linked = link_attribution_periods([period["attribution"] for period in periods if period["status"] == "ok"], method=linking_method, tolerance=tolerance)
    max_residual = max(residuals) if residuals else None
    return {
        "status": "ok" if not missing else "partial",
        "period": {
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "period_count": len(periods),
            "complete_period_count": len([period for period in periods if period["status"] == "ok"]),
        },
        "benchmark_index_code": benchmark_index_code,
        "periods": periods,
        "linked_attribution": linked,
        "reconciliation": {
            "max_abs_active_residual": max_residual,
            "tolerance": tolerance,
            "within_tolerance": max_residual is None or max_residual <= tolerance,
            "residual_policy": "u is read from persisted specific_returns; residual shows realized return minus persisted X*f+u and is no longer forced to zero by construction.",
        },
        "missing": missing,
        "provenance": {
            "pit": "uses t-1 factor_exposures and t factor_returns/qfq excess returns; all records are <= their period date",
            "specific_return_source": "persisted specific_returns table",
            "specific_return_gate": "verify_specific_returns_against_risk_model compares persisted frozen u with rebuilt persisted-X/f/qfq u",
            "linking_method": linked["method"],
        },
    }


def _period_attribution(
    *,
    return_date: date,
    exposure_date: date,
    holdings: Mapping[str, float],
    benchmark_index_code: str,
    tolerance: float,
    context: _AttributionBatchContext,
) -> dict[str, Any]:
    benchmark = context.benchmark_for(exposure_date)
    codes = sorted(set(holdings) | set(benchmark))
    factor_rows = context.factor_returns_for(return_date)
    factors = [str(row["factor"]) for row in factor_rows if row.get("factor")]
    factor_returns = [to_float(row.get("ret")) for row in factor_rows if row.get("factor")]
    if not codes or not factors:
        return _period_missing(return_date, exposure_date, "missing_factor_returns_or_universe")

    styles = style_exposures(context.factor_exposures_for(exposure_date, codes))
    panel_context = context.panel_context_for(exposure_date, codes)
    returns = _return_map(context.return_panel_for(return_date))
    persisted_specific = _specific_return_map(context.specific_returns_for(return_date, codes))
    cov_rows = context.factor_covariance_for(exposure_date)
    specific_var_rows = context.specific_risk_for(exposure_date, codes)
    factor_cov = _covariance_for_factors(cov_rows, factors)
    specific_var = _specific_variance_for_codes(specific_var_rows, codes)

    exposures = [_exposures_for_code(code, factors=factors, styles=styles.get(code, {}), context=panel_context.get(code, {})) for code in codes]
    realized = [returns.get(code) for code in codes]
    specific = [persisted_specific.get(code) for code in codes]
    attribution = single_period_attribution(
        holdings_weights=[float(holdings.get(code, 0.0)) for code in codes],
        benchmark_weights=[float(benchmark.get(code, 0.0)) for code in codes],
        exposures=exposures,
        factor_returns=factor_returns,
        specific_returns=specific,
        realized_returns=realized,
        factor_names=factors,
        asset_ids=codes,
        factor_covariance=factor_cov,
        specific_variance=specific_var,
        tolerance=tolerance,
    )
    return {
        "status": "ok" if attribution["status"] == "ok" else "partial",
        "period": {"return_date": return_date.isoformat(), "exposure_date": exposure_date.isoformat()},
        "factor_contributions": attribution["factor_contributions"],
        "specific": attribution["specific"],
        "returns": attribution["returns"],
        "residual": attribution["residual"],
        "risk_decomposition": attribution["risk_decomposition"],
        "attribution": attribution,
        "missing": attribution["coverage"]["missing"],
        "provenance": {
            "factor_returns_date": return_date.isoformat(),
            "factor_exposures_date": exposure_date.isoformat(),
            "return_panel_date": return_date.isoformat(),
            "specific_returns_date": return_date.isoformat(),
            "specific_return_source": "persisted specific_returns table",
            "benchmark_as_of": exposure_date.isoformat(),
            "factor_covariance_max_date": _max_date(cov_rows),
            "specific_risk_max_date": _max_date(specific_var_rows),
        },
    }


def _period_missing(return_date: date, exposure_date: date, reason: str) -> dict[str, Any]:
    return {
        "status": "insufficient_data",
        "period": {"return_date": return_date.isoformat(), "exposure_date": exposure_date.isoformat()},
        "factor_contributions": [],
        "specific": {},
        "returns": {},
        "residual": {},
        "risk_decomposition": None,
        "attribution": None,
        "missing": {reason: {"count": 1, "samples": [return_date.isoformat()]}},
        "provenance": {},
    }


def _exposures_for_code(code: str, *, factors: list[str], styles: Mapping[str, Any], context: Mapping[str, Any]) -> list[float | None]:
    industry = str(context.get("industry_code") or "")
    values: list[float | None] = []
    for factor in factors:
        if factor == "country":
            values.append(1.0)
        elif factor.startswith("industry:"):
            values.append(1.0 if industry and factor == f"industry:{industry}" else 0.0)
        elif factor.startswith("style:"):
            value = to_float(styles.get(factor.replace("style:", "", 1)))
            values.append(0.0 if value is None else value)
        else:
            value = to_float(styles.get(factor))
            values.append(0.0 if value is None else value)
    return values


def _specific_return(realized: float | None, exposures: list[float | None], factor_returns: list[float | None]) -> float | None:
    if realized is None or any(value is None for value in exposures) or any(value is None for value in factor_returns):
        return None
    return float(realized) - float(np.dot(np.asarray(exposures, dtype=float), np.asarray(factor_returns, dtype=float)))


def _return_map(panel: Mapping[str, Any]) -> dict[str, float]:
    return {
        str(row["ts_code"]).upper(): float(row["excess_ret"])
        for row in panel.get("rows", [])
        if row.get("ts_code") and to_float(row.get("excess_ret")) is not None
    }


def _specific_return_map(rows: list[dict[str, Any]]) -> dict[str, float]:
    return {
        str(row["ts_code"]).upper(): float(row["specific_return"])
        for row in rows
        if row.get("ts_code") and to_float(row.get("specific_return")) is not None
    }


def _covariance_for_factors(rows: list[dict[str, Any]], factors: list[str]) -> list[list[float]] | None:
    available, matrix = factor_covariance(rows)
    if not available or any(factor not in available for factor in factors):
        return None
    idx = {factor: pos for pos, factor in enumerate(available)}
    arr = np.asarray(matrix, dtype=float)
    return [[float(arr[idx[i], idx[j]]) for j in factors] for i in factors]


def _specific_variance_for_codes(rows: list[dict[str, Any]], codes: list[str]) -> list[float] | None:
    by_code = {str(row.get("ts_code") or "").upper(): to_float(row.get("var")) for row in rows if row.get("ts_code")}
    if any(by_code.get(code) is None for code in codes):
        return None
    return [float(by_code[code]) for code in codes]


def _timeline(values: Mapping[date | str, Mapping[str, float]]) -> list[tuple[date, dict[str, float]]]:
    rows = []
    for raw_date, weights in values.items():
        item_date = _date_or_raise(raw_date, "holdings date")
        rows.append((item_date, {str(code).upper(): float(weight) for code, weight in weights.items()}))
    return sorted(rows, key=lambda item: item[0])


def _latest_weights(timeline: list[tuple[date, dict[str, float]]], as_of: date) -> dict[str, float] | None:
    latest = None
    for item_date, weights in timeline:
        if item_date <= as_of:
            latest = weights
        else:
            break
    return latest


def _date_or_raise(value: date | str, name: str) -> date:
    parsed = pit_data_repository.date_value(value)
    if parsed is None:
        raise ValueError(f"invalid {name}: {value}")
    return parsed


def _record_missing(missing: dict[str, Any], reason: str, sample: str) -> None:
    bucket = missing.setdefault(reason, {"count": 0, "samples": []})
    bucket["count"] += 1
    if len(bucket["samples"]) < 5:
        bucket["samples"].append(sample)


def _merge_missing(target: dict[str, Any], source: Mapping[str, Any]) -> None:
    for reason, payload in source.items():
        for sample in payload.get("samples", []):
            _record_missing(target, reason, sample)


def _max_date(rows: list[dict[str, Any]]) -> str | None:
    values = [pit_data_repository.date_value(row.get("trade_date")) for row in rows]
    valid = [value for value in values if value is not None]
    return max(valid).isoformat() if valid else None
