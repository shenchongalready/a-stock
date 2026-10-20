"""risk_model_service 拆分 · persist(persist_style/factor/risk 落库 + 读回 + 可变缓存全局)。GOD-FILE-SPLIT-001 B2 纯移零逻辑改。"""
from __future__ import annotations

import multiprocessing
import time
from bisect import bisect_left, bisect_right, insort
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from typing import Any, Callable

import numpy as np

from src.infrastructure.postgres import dispose_engine
from src.quant.factor_evaluation import evaluate_factor_panel
from src.quant.risk_model.exposures import STYLE_FACTORS, build_style_exposures
from src.quant.risk_model.panel import assemble_estimation_panel_from_rows
from src.quant.risk_model.regression import align_lagged_exposure_returns, cross_section_factor_returns
from src.quant.risk_model.risk import factor_covariance, specific_risk
from src.quant.risk_model.specific_risk import (
    specific_risk_from_raw_statistics,
    specific_risk_raw_statistics,
)
from src.quant.risk_model.validation import style_exposure_orthogonality_report
from src.repositories import pit_data_repository, risk_model_repository
from src.services.data_sync.data_sync_unit_service import (
    heartbeat_units,
    mark_unit_failed,
    mark_unit_ok,
    prepare_sync_units,
    unit_status_counts,
)
from src.services.factor.risk_model_vra_service import apply_vra_to_factor_covariance_result


RISK_MODEL_DAILY_GROUP = "risk-model:daily"
RISK_MODEL_FACTOR_RETURN_HISTORY_DAYS = 420
RISK_MODEL_SPECIFIC_RETURN_HISTORY_DAYS = 140

_BULK_EXPOSURE_STORE: risk_model_repository.BulkEstimationPanelStore | None = None
_PERSISTED_EXPOSURE_PANEL_CACHE: dict[date, dict[str, Any] | None] = {}


def persist_style_exposures(as_of: date | str, *, force: bool = False) -> dict[str, Any]:
    as_of_date = _date_or_raise(as_of, "as_of")
    if not force:
        existing = risk_model_repository.factor_exposures_as_of(as_of_date, exact=True)
        existing_styles = {str(row.get("factor")) for row in existing if row.get("factor") is not None}
        if existing and all(factor in existing_styles for factor in STYLE_FACTORS):
            return {
                "as_of": as_of_date.isoformat(),
                "rows": len({str(row.get("ts_code")) for row in existing if row.get("ts_code")}),
                "rows_written": 0,
                "style_coverage": {factor: sum(1 for row in existing if row.get("factor") == factor) for factor in STYLE_FACTORS},
                "missing_styles": [],
                "cached": True,
            }
    panel = assemble_style_exposures(as_of_date)
    rows_written = risk_model_repository.upsert_factor_exposures(as_of_date, panel)
    _PERSISTED_EXPOSURE_PANEL_CACHE.pop(as_of_date, None)
    style_coverage = {
        factor: int((panel.get("diagnostics", {}).get(factor) or {}).get("coverage_count") or 0)
        for factor in STYLE_FACTORS
    }
    return {
        "as_of": as_of_date.isoformat(),
        "rows": len(panel.get("rows", [])),
        "rows_written": rows_written,
        "style_coverage": style_coverage,
        "missing_styles": [factor for factor, count in style_coverage.items() if count <= 0],
        "cached": False,
    }



def persist_factor_returns(return_as_of: date | str) -> dict[str, Any]:
    return_date = _date_or_raise(return_as_of, "return_as_of")
    exposure_date = risk_model_repository.previous_trade_date(return_date)
    if exposure_date is None:
        return {"return_as_of": return_date.isoformat(), "skipped": True, "reason": "missing_previous_trade_date"}
    exposure_panel = _persisted_exposure_panel(exposure_date)
    if exposure_panel is None:
        persist_style_exposures(exposure_date)
        exposure_panel = _persisted_exposure_panel(exposure_date)
    if exposure_panel is None:
        return {"return_as_of": return_date.isoformat(), "skipped": True, "reason": "missing_previous_exposures"}
    return_panel = risk_model_repository.load_fast_return_panel(return_date)
    rows = align_lagged_exposure_returns([exposure_panel], [return_panel])
    result = cross_section_factor_returns(rows)
    rows_written = risk_model_repository.upsert_factor_returns(return_date, result)
    specific_returns_written = risk_model_repository.upsert_specific_returns(return_date, _specific_returns_from_persisted(return_date))
    styles_used = sorted(result.get("factor_returns", {}).get("styles", {}).keys())
    return {
        "return_as_of": return_date.isoformat(),
        "exposure_as_of": exposure_date.isoformat(),
        "rows_written": rows_written,
        "specific_returns_written": specific_returns_written,
        "n_obs": result.get("diagnostics", {}).get("n_obs"),
        "weighted_r2": result.get("diagnostics", {}).get("weighted_r2"),
        "styles_used": styles_used,
        "missing_styles": [factor for factor in STYLE_FACTORS if factor not in styles_used],
        "specific_returns": result.get("specific_returns", []),
    }



def persist_risk_forecast(as_of: date | str, *, current_specific_returns: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    as_of_date = _date_or_raise(as_of, "as_of")
    covariance = persist_factor_covariance_forecast(as_of_date)
    specific_history = risk_model_repository.specific_returns_between(
        start_date=as_of_date - timedelta(days=RISK_MODEL_SPECIFIC_RETURN_HISTORY_DAYS) + timedelta(days=1),
        end_date=as_of_date - timedelta(days=1),
    )
    if current_specific_returns:
        for row in current_specific_returns:
            specific_history.append({**row, "trade_date": as_of_date.isoformat()})
    specific_result = specific_risk(specific_history)
    specific_written = risk_model_repository.upsert_specific_risk(as_of_date, specific_result)
    return {
        **covariance,
        "specific_history_rows": len(specific_history),
        "specific_written": specific_written,
        "specific_diagnostics": specific_result.get("diagnostics"),
    }


def persist_factor_covariance_forecast(as_of: date | str) -> dict[str, Any]:
    as_of_date = _date_or_raise(as_of, "as_of")
    factor_history = risk_model_repository.factor_returns_history(
        as_of_date,
        lookback_days=RISK_MODEL_FACTOR_RETURN_HISTORY_DAYS,
    )
    covariance_written = 0
    covariance_result: dict[str, Any] | None = None
    factor_history_dates = {str(row.get("trade_date")) for row in factor_history if row.get("trade_date") is not None}
    if len(factor_history_dates) >= 2:
        try:
            covariance_result = factor_covariance(factor_history)
        except ValueError as exc:
            if not _is_insufficient_covariance_error(exc):
                raise
            covariance_result = {"diagnostics": {"status": "insufficient_history", "reason": str(exc)}}
        else:
            covariance_result = apply_vra_to_factor_covariance_result(as_of_date, covariance_result, factor_history)
            covariance_written = risk_model_repository.upsert_factor_covariance(as_of_date, covariance_result)
    return {
        "as_of": as_of_date.isoformat(),
        "factor_history_rows": len(factor_history),
        "covariance_written": covariance_written,
        "covariance_factor_count": (covariance_result or {}).get("diagnostics", {}).get("factor_count"),
    }


def persist_specific_risk_chunked(
    as_of: date | str,
    *,
    chunk_size: int,
    progress_callback: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    """Compute the global shrinkage result with bounded per-code histories."""

    as_of_date = _date_or_raise(as_of, "as_of")
    start_date = as_of_date - timedelta(days=RISK_MODEL_SPECIFIC_RETURN_HISTORY_DAYS) + timedelta(days=1)
    codes = risk_model_repository.specific_return_codes_between(
        start_date=start_date,
        end_date=as_of_date,
    )
    bounded_chunk = max(int(chunk_size), 1)
    raw_statistics: list[dict[str, Any]] = []
    history_rows = 0
    chunks = 0
    for start in range(0, len(codes), bounded_chunk):
        chunk_codes = codes[start : start + bounded_chunk]
        rows = risk_model_repository.specific_returns_between(
            start_date=start_date,
            end_date=as_of_date,
            ts_codes=chunk_codes,
        )
        history_rows += len(rows)
        raw_statistics.extend(specific_risk_raw_statistics(rows))
        chunks += 1
        if progress_callback is not None:
            progress_callback(min(start + len(chunk_codes), len(codes)), len(codes))
    result = specific_risk_from_raw_statistics(raw_statistics)
    specific_written = risk_model_repository.upsert_specific_risk(as_of_date, result)
    return {
        "as_of": as_of_date.isoformat(),
        "specific_history_rows": history_rows,
        "specific_written": specific_written,
        "specific_diagnostics": result.get("diagnostics"),
        "chunks": chunks,
        "chunk_size": bounded_chunk,
    }



def _bulk_persist_style_exposures(
    store: risk_model_repository.BulkEstimationPanelStore,
    dates: list[date],
    *,
    workers: int,
    force: bool = False,
    force_start: date | None = None,
    force_end: date | None = None,
    progress_callback: Any | None = None,
    cancel_check: Any | None = None,
) -> dict[date, dict[str, Any]]:
    force_dates: set[date] = set(dates) if force else set()
    if not force and (force_start is not None or force_end is not None):
        lower = force_start or min(dates)
        upper = force_end or max(dates)
        force_dates = {trade_date for trade_date in dates if lower <= trade_date <= upper}
    cached_dates = [trade_date for trade_date in dates if trade_date not in force_dates]
    cached_results = {} if force else _cached_bulk_exposure_results(cached_dates)
    pending_dates = [trade_date for trade_date in dates if trade_date not in cached_results]
    if progress_callback:
        progress_callback(len(cached_results), len(dates), f"risk model bulk exposures cached {len(cached_results)}/{len(dates)}")
    if not pending_dates:
        return cached_results

    def run_one(trade_date: date) -> tuple[date, dict[str, Any]]:
        if cancel_check and cancel_check():
            return trade_date, {"as_of": trade_date.isoformat(), "ok": False, "cancelled": True}
        panel = assemble_bulk_style_exposures(store, trade_date)
        return trade_date, _persist_bulk_exposure_panel(trade_date, panel)

    results: dict[date, dict[str, Any]] = dict(cached_results)
    if workers <= 1 or len(pending_dates) <= 1:
        for trade_date in pending_dates:
            try:
                key, value = run_one(trade_date)
            except Exception as exc:  # noqa: BLE001 - caller records failed unit
                key, value = trade_date, {"as_of": trade_date.isoformat(), "ok": False, "error": str(exc)[:1000]}
            results[key] = value
            if progress_callback:
                progress_callback(len(results), len(dates), f"risk model bulk exposure {key.isoformat()}")
        return results
    try:
        multiprocessing.set_start_method("fork", force=False)
    except RuntimeError:
        pass
    global _BULK_EXPOSURE_STORE
    _BULK_EXPOSURE_STORE = store
    try:
        context = multiprocessing.get_context("fork")
        with ProcessPoolExecutor(max_workers=workers, mp_context=context) as executor:
            futures = {executor.submit(_build_bulk_style_exposure_in_child, trade_date): trade_date for trade_date in pending_dates}
            for future in as_completed(futures):
                trade_date = futures[future]
                try:
                    panel = future.result()
                    results[trade_date] = _persist_bulk_exposure_panel(trade_date, panel)
                except Exception as exc:  # noqa: BLE001 - caller records failed unit
                    results[trade_date] = {"as_of": trade_date.isoformat(), "ok": False, "error": str(exc)[:1000]}
                if progress_callback:
                    progress_callback(len(results), len(dates), f"risk model bulk exposure {trade_date.isoformat()}")
    except Exception:
        # legit 独立并发(最后清理车重盘 2026-07-09·留):PPE 主路径(fork 子进程构 panel)失败后的
        # TPE fallback 分支——run_parallel_pool 无进程池/fallback 语义,硬并会拆掉双池兜底结构
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = {executor.submit(run_one, trade_date): trade_date for trade_date in dates}
            for future in as_completed(futures):
                trade_date = futures[future]
                try:
                    key, value = future.result()
                except Exception as exc:  # noqa: BLE001 - caller records failed unit
                    key, value = trade_date, {"as_of": trade_date.isoformat(), "ok": False, "error": str(exc)[:1000]}
                results[key] = value
                if progress_callback:
                    progress_callback(len(results), len(dates), f"risk model bulk exposure {key.isoformat()}")
    return results



def _build_bulk_style_exposure_in_child(trade_date: date) -> dict[str, Any]:
    dispose_engine()
    if _BULK_EXPOSURE_STORE is None:
        raise RuntimeError("bulk exposure store is not initialized")
    return assemble_bulk_style_exposures(_BULK_EXPOSURE_STORE, trade_date)



def _cached_bulk_exposure_results(dates: list[date]) -> dict[date, dict[str, Any]]:
    counts: dict[date, dict[str, int]] = {}
    for index in range(0, len(dates), 64):
        counts.update(risk_model_repository.factor_exposure_style_counts(dates[index : index + 64]))
    results: dict[date, dict[str, Any]] = {}
    for trade_date in dates:
        style_counts = counts.get(trade_date) or {}
        if not style_counts or any(int(style_counts.get(factor) or 0) <= 0 for factor in STYLE_FACTORS):
            continue
        results[trade_date] = {
            "as_of": trade_date.isoformat(),
            "rows": max(int(count) for count in style_counts.values()),
            "rows_written": 0,
            "style_coverage": {factor: int(style_counts.get(factor) or 0) for factor in STYLE_FACTORS},
            "missing_styles": [],
            "cached": True,
            "bulk": True,
            "ok": True,
        }
    return results



def _persist_bulk_exposure_panel(trade_date: date, panel: dict[str, Any]) -> dict[str, Any]:
    rows_written = risk_model_repository.upsert_factor_exposures(trade_date, panel)
    _PERSISTED_EXPOSURE_PANEL_CACHE.pop(trade_date, None)
    style_coverage = {
        factor: int((panel.get("diagnostics", {}).get(factor) or {}).get("coverage_count") or 0)
        for factor in STYLE_FACTORS
    }
    return {
        "as_of": trade_date.isoformat(),
        "rows": len(panel.get("rows", [])),
        "rows_written": rows_written,
        "style_coverage": style_coverage,
        "missing_styles": [factor for factor, count in style_coverage.items() if count <= 0],
        "cached": False,
        "bulk": True,
        "ok": True,
    }



def _persist_risk_forecast_from_history(
    as_of_date: date,
    *,
    factor_history: list[dict[str, Any]],
    specific_history: list[dict[str, Any]],
    current_specific_returns: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    covariance_written = 0
    covariance_result: dict[str, Any] | None = None
    factor_history_dates = {str(row.get("trade_date")) for row in factor_history if row.get("trade_date") is not None}
    if len(factor_history_dates) >= 2:
        try:
            covariance_result = factor_covariance(factor_history)
        except ValueError as exc:
            if not _is_insufficient_covariance_error(exc):
                raise
            covariance_result = {"diagnostics": {"status": "insufficient_history", "reason": str(exc)}}
        else:
            covariance_result = apply_vra_to_factor_covariance_result(as_of_date, covariance_result, factor_history)
            covariance_written = risk_model_repository.upsert_factor_covariance(as_of_date, covariance_result)
    specific_input = list(specific_history)
    if current_specific_returns:
        for row in current_specific_returns:
            specific_input.append({**row, "trade_date": as_of_date.isoformat()})
    specific_result = specific_risk(specific_input)
    specific_written = risk_model_repository.upsert_specific_risk(as_of_date, specific_result)
    return {
        "as_of": as_of_date.isoformat(),
        "factor_history_rows": len(factor_history),
        "covariance_written": covariance_written,
        "covariance_factor_count": (covariance_result or {}).get("diagnostics", {}).get("factor_count"),
        "specific_history_rows": len(specific_input),
        "specific_written": specific_written,
        "specific_diagnostics": specific_result.get("diagnostics"),
    }



def _persisted_exposure_panel(as_of: date) -> dict[str, Any] | None:
    if as_of in _PERSISTED_EXPOSURE_PANEL_CACHE:
        return _PERSISTED_EXPOSURE_PANEL_CACHE[as_of]
    exposure_rows = risk_model_repository.factor_exposures_as_of(as_of, exact=True)
    if not exposure_rows:
        _PERSISTED_EXPOSURE_PANEL_CACHE[as_of] = None
        return None
    context_by_code = risk_model_repository.load_exposure_panel_context(
        as_of,
        ts_codes=sorted({str(row.get("ts_code") or "").upper() for row in exposure_rows if row.get("ts_code")}),
    )
    grouped: dict[str, dict[str, Any]] = {}
    for row in exposure_rows:
        code = str(row.get("ts_code") or "").upper()
        context = context_by_code.get(code)
        if not context:
            continue
        item = grouped.setdefault(
            code,
            {
                "ts_code": code,
                "as_of": as_of.isoformat(),
                "mcap": context.get("mcap"),
                "industry_code": context.get("industry_code"),
                "exposures": {},
            },
        )
        item["exposures"][str(row["factor"])] = row.get("value")
    panel = {"as_of": as_of.isoformat(), "rows": list(grouped.values())}
    _PERSISTED_EXPOSURE_PANEL_CACHE[as_of] = panel
    return panel



def _specific_return_history(as_of: date) -> list[dict[str, Any]]:
    history: list[dict[str, Any]] = []
    dates = risk_model_repository.factor_return_dates(as_of, lookback_days=RISK_MODEL_SPECIFIC_RETURN_HISTORY_DAYS)
    for return_date in dates:
        if return_date == as_of:
            continue
        history.extend(_specific_returns_from_persisted(return_date))
    return history



def _specific_returns_from_persisted(return_date: date) -> list[dict[str, Any]]:
    exposure_date = risk_model_repository.previous_trade_date(return_date)
    if exposure_date is None:
        return []
    exposure_panel = _persisted_exposure_panel(exposure_date)
    factor_rows = risk_model_repository.factor_returns_as_of(return_date, exact=True)
    if exposure_panel is None or not factor_rows:
        return []
    returns_by_factor = {str(row.get("factor")): row.get("ret") for row in factor_rows if row.get("factor") is not None}
    return_panel = risk_model_repository.load_fast_return_panel(return_date)
    rows = align_lagged_exposure_returns([exposure_panel], [return_panel])
    out: list[dict[str, Any]] = []
    for row in rows:
        exposures = row.get("exposures") if isinstance(row.get("exposures"), dict) else {}
        industry_code = str(row.get("industry_code") or "")
        predicted = _float_or_zero(returns_by_factor.get("country"))
        predicted += _float_or_zero(returns_by_factor.get(f"industry:{industry_code}"))
        for factor in STYLE_FACTORS:
            value = exposures.get(factor)
            ret = returns_by_factor.get(f"style:{factor}")
            if value is None or ret is None:
                continue
            predicted += float(value) * float(ret)
        actual = row.get("excess_ret")
        if actual is None:
            continue
        out.append(
            {
                "trade_date": return_date.isoformat(),
                "ts_code": row.get("ts_code"),
                "industry_code": industry_code,
                "specific_return": float(actual) - predicted,
                "return": actual,
                "predicted_return": predicted,
            }
        )
    return out




__all__ = [
    "RISK_MODEL_DAILY_GROUP",
    "RISK_MODEL_FACTOR_RETURN_HISTORY_DAYS",
    "RISK_MODEL_SPECIFIC_RETURN_HISTORY_DAYS",
    "_BULK_EXPOSURE_STORE",
    "_PERSISTED_EXPOSURE_PANEL_CACHE",
    "persist_style_exposures",
    "persist_factor_returns",
    "persist_risk_forecast",
    "persist_factor_covariance_forecast",
    "persist_specific_risk_chunked",
    "_bulk_persist_style_exposures",
    "_build_bulk_style_exposure_in_child",
    "_cached_bulk_exposure_results",
    "_persist_bulk_exposure_panel",
    "_persist_risk_forecast_from_history",
    "_persisted_exposure_panel",
    "_specific_return_history",
    "_specific_returns_from_persisted",
]

# ── 底部 sibling 交叉 import(破环)──
from src.services.factor.risk_model_service_parts.compute import (  # noqa: E402
    _date_or_raise,
    assemble_style_exposures,
    _is_insufficient_covariance_error,
    _float_or_zero,
)
from src.services.factor.risk_model_service_parts.bulk import assemble_bulk_style_exposures  # noqa: E402
