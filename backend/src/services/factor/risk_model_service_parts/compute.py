"""risk_model_service 拆分 · compute(run/evaluate 编排 + assemble 原语 + 校验 + 共享 helper)。GOD-FILE-SPLIT-001 B2 纯移零逻辑改。"""
from __future__ import annotations

import multiprocessing
import time
from bisect import bisect_left, bisect_right, insort
from datetime import date, timedelta
from typing import Any

import numpy as np

from src.config import risk_model_config as risk_cfg
from src.infrastructure.postgres import dispose_engine
from src.quant.factor_evaluation import evaluate_factor_panel
from src.quant.risk_model.exposures import STYLE_FACTORS, build_style_exposures
from src.quant.risk_model.panel import assemble_estimation_panel_from_rows
from src.quant.risk_model.regression import align_lagged_exposure_returns, cross_section_factor_returns
from src.quant.risk_model.risk import factor_covariance, specific_risk
from src.quant.risk_model.validation import style_exposure_orthogonality_report
from src.repositories import pit_data_repository, risk_model_repository
from src.services.data_sync.data_sync_unit_service import (
    heartbeat_units,
    mark_unit_failed,
    mark_unit_failed_fenced,
    mark_unit_ok,
    mark_unit_ok_fenced,
    prepare_sync_units,
)
from src.services.factor.risk_model_service_parts.memory import (
    RiskModelMemoryLimitExceeded,
    RiskModelUnitCheckpoint,
)
from src.services.factor.risk_model_vra_service import apply_vra_to_factor_covariance_result


RISK_MODEL_DAILY_GROUP = "risk-model:daily"
RISK_MODEL_FACTOR_RETURN_HISTORY_DAYS = 420
RISK_MODEL_SPECIFIC_RETURN_HISTORY_DAYS = 140
RISK_MODEL_UNIVERSE_FLOOR_RATIO = 0.90


class RiskModelOutputContractError(RuntimeError):
    """Typed failure raised before an incomplete daily unit can be marked OK."""

    def __init__(self, code: str, artifact: str, actual: int, minimum: int) -> None:
        self.code = str(code)
        self.artifact = str(artifact)
        self.actual = int(actual)
        self.minimum = int(minimum)
        super().__init__(
            f"{self.code}: {self.artifact} has {self.actual} rows; minimum is {self.minimum}"
        )


def assemble_estimation_panel(
    as_of: date | str,
    *,
    benchmark_index_codes: tuple[str, ...] = risk_model_repository.DEFAULT_BENCHMARK_INDEXES,
    industry_level: int = 1,
    include_histories: bool = False,
) -> dict[str, Any]:
    as_of_date = pit_data_repository.date_value(as_of)
    if as_of_date is None:
        raise ValueError(f"invalid as_of date: {as_of}")
    rows = (
        risk_model_repository.load_estimation_panel_rows_with_batch_histories(as_of_date)
        if include_histories
        else risk_model_repository.load_estimation_panel_rows(as_of_date, include_histories=False)
    )
    ts_codes = [str(row.get("ts_code") or "").upper() for row in rows if row.get("ts_code")]
    industries = risk_model_repository.industries_as_of(ts_codes, as_of_date, level=industry_level)
    benchmarks = risk_model_repository.benchmark_memberships_as_of(as_of_date, index_codes=benchmark_index_codes)
    return assemble_estimation_panel_from_rows(
        rows,
        as_of=as_of_date,
        industries=industries,
        benchmark_memberships=benchmarks,
    )



def assemble_style_exposures(as_of: date | str) -> dict[str, Any]:
    return build_style_exposures(assemble_estimation_panel(as_of, include_histories=True))



def estimate_cross_section_factor_returns(
    return_as_of: date | str,
    *,
    exposure_as_of: date | str | None = None,
) -> dict[str, Any]:
    return_date = pit_data_repository.date_value(return_as_of)
    if return_date is None:
        raise ValueError(f"invalid return_as_of date: {return_as_of}")
    exposure_date = pit_data_repository.date_value(exposure_as_of) if exposure_as_of is not None else risk_model_repository.previous_trade_date(return_date)
    if exposure_date is None:
        raise ValueError(f"missing previous trade date for {return_date.isoformat()}")
    if exposure_date >= return_date:
        raise ValueError("exposure_as_of must be strictly earlier than return_as_of")

    exposure_panel = _persisted_exposure_panel(exposure_date) or assemble_style_exposures(exposure_date)
    return_panel = risk_model_repository.load_fast_return_panel(return_date)
    rows = align_lagged_exposure_returns([exposure_panel], [return_panel])
    result = cross_section_factor_returns(rows)
    result["as_of"] = return_date.isoformat()
    result["exposure_as_of"] = exposure_date.isoformat()
    result["return_as_of"] = return_date.isoformat()
    return result



def run_risk_model_daily_backfill(
    *,
    start_date: date,
    end_date: date,
    max_units: int = 1,
    task_run_id: int | None = None,
    progress_callback: Any | None = None,
    cancel_check: Any | None = None,
) -> dict[str, Any]:
    prepared = prepare_risk_model_daily_units(start_date=start_date, end_date=end_date, task_run_id=task_run_id)
    target_dates = _prepared_target_dates(prepared)
    orphan_reclaimed: list[dict[str, Any]] = []
    if task_run_id is not None:
        orphan_reclaimed = risk_model_repository.reclaim_expired_risk_model_daily_orphans(
            group_key=RISK_MODEL_DAILY_GROUP,
            target_dates=target_dates,
            task_run_id=int(task_run_id),
            stale_minutes=risk_cfg.RISK_MODEL_DAILY_ORPHAN_STALE_MINUTES,
        )
    claimed = _claim_risk_model_daily_units(
        target_dates=target_dates,
        limit=max(1, int(max_units)),
        task_run_id=task_run_id,
    )
    results: list[dict[str, Any]] = []
    total = len(claimed)
    for idx, unit in enumerate(claimed, start=1):
        if cancel_check and cancel_check():
            break
        if progress_callback:
            progress_callback(idx - 1, total, f"risk model daily {unit.get('window_start')}")
        results.append(_process_daily_unit(unit, cancel_check=cancel_check))
    if progress_callback:
        progress_callback(len(results), total, "risk model daily backfill completed")
    return {
        "prepared": prepared,
        "claimed": len(claimed),
        "processed": len(results),
        "orphan_reclaimed": len(orphan_reclaimed),
        "ok": sum(1 for item in results if item.get("ok")),
        "failed": sum(1 for item in results if not item.get("ok")),
        "unit_counts": _target_unit_status_counts(target_dates),
        "required_artifacts": _aggregate_daily_output_contracts(results),
        "results": results,
    }



def run_risk_model_bulk_backfill(
    *,
    start_date: date,
    end_date: date,
    workers: int = 1,
    max_units: int | None = None,
    force_exposures: bool = False,
    force_exposure_start: date | None = None,
    force_exposure_end: date | None = None,
    task_run_id: int | None = None,
    progress_callback: Any | None = None,
    cancel_check: Any | None = None,
) -> dict[str, Any]:
    prepared = prepare_risk_model_daily_units(start_date=start_date, end_date=end_date, task_run_id=task_run_id)
    claim_limit = max(1, int(max_units)) if max_units is not None else 100000
    target_dates = _prepared_target_dates(prepared)
    claimed = _claim_risk_model_daily_units(
        target_dates=target_dates,
        limit=claim_limit,
        task_run_id=task_run_id,
    )
    if not claimed:
        return {
            "prepared": prepared,
            "claimed": 0,
            "processed": 0,
            "ok": 0,
            "failed": 0,
            "unit_counts": _target_unit_status_counts(target_dates),
            "results": [],
        }
    units_by_date: dict[date, dict[str, Any]] = {}
    for unit in claimed:
        trade_date = pit_data_repository.date_value(unit.get("window_start"))
        if trade_date is not None:
            units_by_date[trade_date] = unit
    if not units_by_date:
        return {
            "prepared": prepared,
            "claimed": len(claimed),
            "processed": 0,
            "ok": 0,
            "failed": len(claimed),
            "unit_counts": _target_unit_status_counts(target_dates),
            "results": [],
        }
    ordered_dates = sorted(units_by_date)
    claimed_unit_ids = [int(units_by_date[trade_date]["id"]) for trade_date in ordered_dates]
    stage_seconds: dict[str, float] = {
        "context_load": 0.0,
        "exposures": 0.0,
        "factor_returns": 0.0,
        "specific_risk": 0.0,
        "checkpoint": 0.0,
    }
    if progress_callback:
        progress_callback(0, len(ordered_dates), "risk model bulk context load")
    context_started = time.perf_counter()
    store = preload_bulk_estimation_panel_store(start_date=ordered_dates[0], end_date=ordered_dates[-1])
    stage_seconds["context_load"] = time.perf_counter() - context_started
    heartbeat_units(claimed_unit_ids)

    def progress_with_heartbeat(done: int, total: int, message: str) -> None:
        heartbeat_units(claimed_unit_ids)
        if progress_callback:
            progress_callback(done, total, message)

    exposure_started = time.perf_counter()
    exposure_results = _bulk_persist_style_exposures(
        store,
        ordered_dates,
        workers=max(1, int(workers)),
        force=force_exposures,
        force_start=force_exposure_start,
        force_end=force_exposure_end,
        progress_callback=progress_with_heartbeat,
        cancel_check=cancel_check,
    )
    stage_seconds["exposures"] = time.perf_counter() - exposure_started
    heartbeat_units(claimed_unit_ids)
    context_started = time.perf_counter()
    batch_context = _BulkRiskBatchContext.load(ordered_dates[0], ordered_dates[-1])
    stage_seconds["context_load"] += time.perf_counter() - context_started
    heartbeat_units(claimed_unit_ids)
    results: list[dict[str, Any]] = []
    total = len(ordered_dates)
    for index, trade_date in enumerate(ordered_dates, start=1):
        unit = units_by_date[trade_date]
        unit_id = int(unit["id"])
        if cancel_check and cancel_check():
            mark_unit_failed(
                unit_id,
                error_code="CANCELLED",
                error_summary="risk model bulk backfill cancelled",
                metadata={"trade_date": trade_date.isoformat()},
            )
            results.append({"unit_id": unit_id, "trade_date": trade_date.isoformat(), "ok": False, "cancelled": True})
            continue
        if progress_callback:
            progress_callback(index - 1, total, f"risk model bulk daily {trade_date.isoformat()}")
        heartbeat_units([unit_id])
        exposure = exposure_results.get(trade_date)
        if not exposure or not exposure.get("ok"):
            error = str((exposure or {}).get("error") or "missing exposure result")
            mark_unit_failed(unit_id, error_code="EXPOSURE_FAILED", error_summary=error[:1000], metadata={"trade_date": trade_date.isoformat()})
            results.append({"unit_id": unit_id, "trade_date": trade_date.isoformat(), "ok": False, "error": error[:300]})
            continue
        try:
            factor_started = time.perf_counter()
            returns = batch_context.persist_factor_returns(trade_date)
            factor_seconds = time.perf_counter() - factor_started
            stage_seconds["factor_returns"] += factor_seconds
            current_specific_returns = returns.get("specific_returns") or []
            history_specific_returns = batch_context.specific_returns_result(trade_date)
            risk_started = time.perf_counter()
            risk = _persist_risk_forecast_from_history(
                trade_date,
                factor_history=batch_context.factor_history(trade_date),
                specific_history=batch_context.specific_history(trade_date),
                current_specific_returns=current_specific_returns,
            )
            risk_seconds = time.perf_counter() - risk_started
            stage_seconds["specific_risk"] += risk_seconds
            batch_context.update_specific_rows(trade_date, history_specific_returns)
            rows_written = int(exposure.get("rows_written") or 0) + int(returns.get("rows_written") or 0)
            rows_written += int(returns.get("specific_returns_written") or 0)
            rows_written += int(risk.get("covariance_written") or 0) + int(risk.get("specific_written") or 0)
            metadata = {
                "trade_date": trade_date.isoformat(),
                "exposures": exposure,
                "factor_returns": returns,
                "risk": risk,
                "bulk": True,
                "stage_seconds": {
                    "factor_returns": round(factor_seconds, 6),
                    "specific_risk": round(risk_seconds, 6),
                },
            }
            checkpoint_started = time.perf_counter()
            mark_unit_ok(unit_id, rows_fetched=int(exposure.get("rows") or 0), rows_written=rows_written, metadata=metadata)
            stage_seconds["checkpoint"] += time.perf_counter() - checkpoint_started
            results.append({"unit_id": unit_id, "trade_date": trade_date.isoformat(), "ok": True, "rows_written": rows_written})
        except Exception as exc:  # noqa: BLE001 - checkpoint unit records failure and continues
            mark_unit_failed(
                unit_id,
                error_code=exc.__class__.__name__[:80],
                error_summary=str(exc)[:1000],
                metadata={"trade_date": trade_date.isoformat(), "bulk": True},
            )
            results.append({"unit_id": unit_id, "trade_date": trade_date.isoformat(), "ok": False, "error": str(exc)[:300]})
    if progress_callback:
        progress_callback(len(results), total, "risk model bulk backfill completed")
    return {
        "prepared": prepared,
        "claimed": len(claimed),
        "processed": len(results),
        "ok": sum(1 for item in results if item.get("ok")),
        "failed": sum(1 for item in results if not item.get("ok")),
        "unit_counts": _target_unit_status_counts(target_dates),
        "stage_seconds": {key: round(value, 6) for key, value in stage_seconds.items()},
        "results": results,
    }



def evaluate_risk_model_validation_window(*, start_date: date, end_date: date) -> dict[str, Any]:
    exposure_rows_by_date: dict[date, list[dict[str, Any]]] = {}
    for row in risk_model_repository.factor_exposures_between(start_date=start_date, end_date=end_date, factors=STYLE_FACTORS):
        trade_date = pit_data_repository.date_value(row.get("trade_date"))
        if trade_date is not None:
            exposure_rows_by_date.setdefault(trade_date, []).append(row)
    # perf F5 修②:日期从已加载 exposure 行派生——消掉 factor_exposure_dates 对 factor_exposures
    # 全窗重复扫(1253 万行)。口径注:旧查询不滤 factor;实际写入 style 全组同日同落·两日期集相等
    # (若未来出现「仅非 style 因子」日,旧口径会把零样本日卷进 zip 相邻配对——派生版跳过更合理)
    exposure_dates = sorted(exposure_rows_by_date)
    context_by_date_code: dict[tuple[date, str], dict[str, Any]] = {}
    for row in risk_model_repository.load_exposure_panel_context_between(start_date=start_date, end_date=end_date):
        trade_date = pit_data_repository.date_value(row.get("trade_date"))
        code = str(row.get("ts_code") or "").upper()
        if trade_date is not None and code:
            context_by_date_code[(trade_date, code)] = row
    return_panels = risk_model_repository.load_fast_return_panels_between(start_date=start_date, end_date=end_date)
    factor_rows: dict[str, list[dict[str, Any]]] = {factor: [] for factor in STYLE_FACTORS}
    evaluated_pairs: list[dict[str, str]] = []
    for exposure_date, return_date in zip(exposure_dates, exposure_dates[1:]):
        exposure_rows = exposure_rows_by_date.get(exposure_date) or []
        return_panel = return_panels.get(return_date) or {"rows": []}
        returns = {str(row.get("ts_code") or "").upper(): row.get("excess_ret") for row in return_panel.get("rows", [])}
        evaluated_pairs.append({"exposure_date": exposure_date.isoformat(), "return_date": return_date.isoformat()})
        for row in exposure_rows:
            factor = str(row.get("factor") or "")
            if factor not in factor_rows:
                continue
            code = str(row.get("ts_code") or "").upper()
            ctx = context_by_date_code.get((exposure_date, code)) or {}
            fwd_return = returns.get(code)
            if fwd_return is None:
                continue
            factor_rows[factor].append(
                {
                    "trade_date": exposure_date.isoformat(),
                    "ts_code": code,
                    "factor_value": row.get("value"),
                    "fwd_return": fwd_return,
                    "industry": ctx.get("industry_code") or "UNKNOWN",
                    "total_mv": ctx.get("mcap"),
                }
            )

    factor_metrics: dict[str, Any] = {}
    for factor, rows in factor_rows.items():
        if not rows:
            factor_metrics[factor] = {"status": "missing", "samples": 0}
            continue
        result = evaluate_factor_panel(
            rows,
            factor=f"risk_model:{factor}",
            higher_is_better=True,
            quantiles=5,
            min_samples_per_date=20,
        )
        factor_metrics[factor] = {"status": "ok", "samples": result["samples"], "metrics": result["metrics"]}

    factor_return_rows = risk_model_repository.factor_returns_history(end_date, lookback_days=max((end_date - start_date).days + 7, 7))
    style_return_rows = [row for row in factor_return_rows if str(row.get("factor", "")).startswith("style:")]
    cumulative_returns = _cumulative_style_returns(style_return_rows)
    factor_return_correlation_matrix = _style_correlation_matrix(style_return_rows)
    orthogonality_health = style_exposure_orthogonality_report(exposure_rows_by_date, context_by_date_code)
    bias_test = _covariance_bias_test(end_date)
    return {
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "exposure_dates": [item.isoformat() for item in exposure_dates],
        "evaluated_pairs": evaluated_pairs,
        "factor_metrics": factor_metrics,
        "cumulative_returns": cumulative_returns,
        "style_correlation_matrix": orthogonality_health["cap_weighted"]["matrix"],
        "style_correlation_metadata": {
            "primary_metric": "cap_weighted_exposure_correlation",
            "threshold_abs": orthogonality_health["threshold_abs"],
            "equal_weighted": "diagnostic-only",
            "factor_return_correlation": "diagnostic-only",
        },
        "style_exposure_correlation_health": orthogonality_health,
        "diagnostic_equal_weighted_style_correlation_matrix": orthogonality_health["diagnostic_equal_weighted"]["matrix"],
        "factor_return_correlation_matrix": factor_return_correlation_matrix,
        "covariance_bias_test": bias_test,
        "status": "ok" if evaluated_pairs else "insufficient_data",
    }



def evaluate_risk_model_validation_segments(
    *,
    start_date: date,
    end_date: date,
    segment_days: int = 365,
) -> dict[str, Any]:
    window = max(int(segment_days), 1)
    segments: list[dict[str, Any]] = []
    current = start_date
    while current <= end_date:
        segment_end = min(end_date, current + timedelta(days=window - 1))
        segments.append(evaluate_risk_model_validation_window(start_date=current, end_date=segment_end))
        current = segment_end + timedelta(days=1)
    return {
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "segment_days": window,
        "segments": segments,
        "method": "segmented RM-6 validation wrapper; each segment uses evaluate_risk_model_validation_window",
    }



def prepare_risk_model_daily_units(*, start_date: date, end_date: date, task_run_id: int | None = None) -> dict[str, Any]:
    dates = risk_model_repository.open_trade_dates(start_date=start_date, end_date=end_date)
    units = [
        {
            "dataset": "risk_model_daily",
            "provider": "internal",
            "entity_type": "trade_date",
            "entity_id": trade_date.isoformat(),
            "window_start": trade_date,
            "window_end": trade_date,
            "idempotency_key": f"risk-model:daily:{trade_date.strftime('%Y%m%d')}",
            "metadata": {"source": "risk_model_service", "trade_date": trade_date.isoformat()},
        }
        for trade_date in dates
    ]
    result = prepare_sync_units(
        group_key=RISK_MODEL_DAILY_GROUP,
        units=units,
        task_run_id=task_run_id,
    )
    return {**result, "target_dates": [trade_date.isoformat() for trade_date in dates]}



def _claim_risk_model_daily_units(
    *,
    target_dates: list[date],
    limit: int,
    task_run_id: int | None = None,
) -> list[dict[str, Any]]:
    return risk_model_repository.claim_risk_model_daily_units(
        group_key=RISK_MODEL_DAILY_GROUP,
        target_dates=target_dates,
        limit=max(int(limit), 1),
        task_run_id=task_run_id,
    )


def _prepared_target_dates(prepared: dict[str, Any]) -> list[date]:
    dates = [
        parsed
        for value in prepared.get("target_dates") or []
        for parsed in [pit_data_repository.date_value(value)]
        if parsed is not None
    ]
    return sorted(set(dates))


def _target_unit_status_counts(target_dates: list[date]) -> dict[str, int]:
    return risk_model_repository.risk_model_daily_unit_status_counts(
        group_key=RISK_MODEL_DAILY_GROUP,
        target_dates=target_dates,
    )



def _next_trade_date(current: date, end_date: date) -> date | None:
    dates = risk_model_repository.open_trade_dates(start_date=current, end_date=end_date)
    for item in dates:
        if item > current:
            return item
    return None



def _cumulative_style_returns(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    by_factor: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        factor = str(row.get("factor") or "").removeprefix("style:")
        by_factor.setdefault(factor, []).append(row)
    result: dict[str, list[dict[str, Any]]] = {}
    for factor, items in by_factor.items():
        total = 0.0
        curve: list[dict[str, Any]] = []
        for row in sorted(items, key=lambda item: str(item.get("trade_date"))):
            value = row.get("ret")
            if value is None:
                continue
            total += float(value)
            curve.append({"trade_date": str(row.get("trade_date")), "cumulative_ret": total})
        result[factor] = curve
    return result



def _style_correlation_matrix(rows: list[dict[str, Any]]) -> dict[str, dict[str, float | None]]:
    dates = sorted({str(row.get("trade_date")) for row in rows if row.get("trade_date") is not None})
    factors = sorted({str(row.get("factor") or "").removeprefix("style:") for row in rows if row.get("factor")})
    values = {(str(row.get("trade_date")), str(row.get("factor") or "").removeprefix("style:")): row.get("ret") for row in rows}
    complete_dates = [trade_date for trade_date in dates if all(values.get((trade_date, factor)) is not None for factor in factors)]
    if len(complete_dates) < 2 or len(factors) < 2:
        return {factor: {other: None for other in factors} for factor in factors}
    matrix = np.asarray([[float(values[(trade_date, factor)]) for factor in factors] for trade_date in complete_dates], dtype=float)
    corr = np.corrcoef(matrix, rowvar=False)
    return {
        factor: {
            other: (None if not np.isfinite(corr[i, j]) else float(corr[i, j]))
            for j, other in enumerate(factors)
        }
        for i, factor in enumerate(factors)
    }



def _covariance_bias_test(as_of: date) -> dict[str, Any]:
    specific_rows = risk_model_repository.specific_risk_as_of(as_of, exact=True)
    var_by_code = {str(row.get("ts_code") or "").upper(): row.get("var") for row in specific_rows if row.get("var") is not None}
    if len(var_by_code) < 20:
        return {"status": "insufficient_data", "reason": "specific_risk variance history not yet available", "non_null_specific_var": len(var_by_code)}
    residuals = _specific_returns_from_persisted(as_of)
    standardized: list[float] = []
    for row in residuals:
        code = str(row.get("ts_code") or "").upper()
        variance = var_by_code.get(code)
        if variance is None or float(variance) <= 0:
            continue
        standardized.append(float(row["specific_return"]) / float(variance) ** 0.5)
    if len(standardized) < 20:
        return {"status": "insufficient_data", "reason": "not enough standardized residuals", "sample_count": len(standardized)}
    std = float(np.std(np.asarray(standardized, dtype=float), ddof=0))
    return {"status": "ok", "sample_count": len(standardized), "standardized_residual_std": std, "target_std": 1.0}



def _is_insufficient_covariance_error(exc: ValueError) -> bool:
    message = str(exc)
    return "not enough factor return history" in message or "degenerate factor covariance forecast" in message



def _process_daily_unit(
    unit: dict[str, Any],
    *,
    cancel_check: Any | None = None,
) -> dict[str, Any]:
    unit_id = int(unit["id"])
    trade_date = pit_data_repository.date_value(unit.get("window_start"))
    if trade_date is None:
        mark_unit_failed(unit_id, error_code="INVALID_DATE", error_summary="missing trade_date")
        return {"unit_id": unit_id, "ok": False, "error": "missing trade_date"}
    input_snapshot = risk_model_repository.risk_model_daily_input_snapshot(trade_date)
    checkpoint = RiskModelUnitCheckpoint(unit, trade_date, input_snapshot=input_snapshot)
    try:
        if cancel_check and cancel_check():
            raise RuntimeError("risk model daily backfill cancelled")

        if "exposures" not in checkpoint.completed_stages:
            checkpoint.stage_start("exposures")
            cached = _cached_bulk_exposure_results([trade_date]).get(trade_date)
            if cached is not None:
                exposures = cached
            else:
                panel = assemble_daily_style_exposures_chunked(
                    trade_date,
                    chunk_size=risk_cfg.RISK_MODEL_DAILY_EXPOSURE_CHUNK_SIZE,
                    progress_callback=lambda done, total: checkpoint.stage_chunk(
                        "exposures",
                        completed=done,
                        total=total,
                    ),
                )
                exposures = _persist_bulk_exposure_panel(trade_date, panel)
                del panel
            checkpoint.stage_complete("exposures", exposures)

        if "factor_returns" not in checkpoint.completed_stages:
            checkpoint.stage_start("factor_returns")
            returns = persist_factor_returns(trade_date)
            checkpoint.stage_complete("factor_returns", returns)
            del returns

        if "factor_covariance" not in checkpoint.completed_stages:
            checkpoint.stage_start("factor_covariance")
            covariance = persist_factor_covariance_forecast(trade_date)
            checkpoint.stage_complete("factor_covariance", covariance)
            del covariance

        if "specific_risk" not in checkpoint.completed_stages:
            checkpoint.stage_start("specific_risk")
            specific = persist_specific_risk_chunked(
                trade_date,
                chunk_size=risk_cfg.RISK_MODEL_DAILY_SPECIFIC_RISK_CHUNK_SIZE,
                progress_callback=lambda done, total: checkpoint.stage_chunk(
                    "specific_risk",
                    completed=done,
                    total=total,
                ),
            )
            checkpoint.stage_complete("specific_risk", specific)
            del specific

        artifacts = checkpoint.checkpoint.get("artifacts") or {}
        exposures = artifacts.get("exposures") or {}
        returns = artifacts.get("factor_returns") or {}
        covariance = artifacts.get("factor_covariance") or {}
        specific = artifacts.get("specific_risk") or {}
        output_contract = _validate_daily_output_contract(
            trade_date,
            input_snapshot=input_snapshot,
        )
        rows_written = int(exposures.get("rows_written") or 0)
        rows_written += int(returns.get("rows_written") or 0)
        rows_written += int(returns.get("specific_returns_written") or 0)
        rows_written += int(covariance.get("covariance_written") or 0)
        rows_written += int(specific.get("specific_written") or 0)
        metadata = checkpoint.terminal_metadata(status="completed")
        metadata["trade_date"] = trade_date.isoformat()
        task_run_id = unit.get("task_run_id")
        if task_run_id is None:
            mark_unit_ok(
                unit_id,
                rows_fetched=int(exposures.get("rows") or 0),
                rows_written=rows_written,
                metadata=metadata,
            )
        else:
            mark_unit_ok_fenced(
                unit_id,
                task_run_id=int(task_run_id),
                attempt_count=int(unit.get("attempt_count") or 0),
                rows_fetched=int(exposures.get("rows") or 0),
                rows_written=rows_written,
                metadata=metadata,
            )
        return {
            "unit_id": unit_id,
            "trade_date": trade_date.isoformat(),
            "ok": True,
            "rows_written": rows_written,
            "required_artifacts": output_contract,
            "checkpoint": checkpoint.checkpoint,
        }
    except Exception as exc:  # noqa: BLE001 - checkpoint unit records failure and continues
        if isinstance(exc, RiskModelMemoryLimitExceeded):
            error_code = "RISK_MODEL_MEMORY_SOFT_LIMIT"
        elif isinstance(exc, RiskModelOutputContractError):
            error_code = exc.code
        else:
            error_code = exc.__class__.__name__[:80]
        metadata = checkpoint.terminal_metadata(status="aborted", reason=str(exc))
        metadata["trade_date"] = trade_date.isoformat()
        task_run_id = unit.get("task_run_id")
        if task_run_id is None:
            mark_unit_failed(
                unit_id,
                error_code=error_code,
                error_summary=str(exc)[:1000],
                metadata=metadata,
            )
        else:
            mark_unit_failed_fenced(
                unit_id,
                task_run_id=int(task_run_id),
                attempt_count=int(unit.get("attempt_count") or 0),
                error_code=error_code,
                error_summary=str(exc)[:1000],
                metadata=metadata,
            )
        return {
            "unit_id": unit_id,
            "trade_date": trade_date.isoformat(),
            "ok": False,
            "error": str(exc)[:300],
            "error_code": error_code,
            "checkpoint": checkpoint.checkpoint,
        }


def _validate_daily_output_contract(
    trade_date: date,
    *,
    input_snapshot: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    dependencies = input_snapshot.get("dependencies") or {}
    source_counts = [
        int((dependencies.get(table_name) or {}).get("row_count") or 0)
        for table_name in ("ts_daily_quotes", "ts_daily_basic", "ts_adj_factors")
    ]
    positive_source_counts = [count for count in source_counts if count > 0]
    universe_floor = max(
        1,
        int(min(positive_source_counts) * RISK_MODEL_UNIVERSE_FLOOR_RATIO)
        if positive_source_counts
        else 1,
    )
    counts = risk_model_repository.risk_model_daily_output_counts(trade_date)
    minimums = {
        "factor_exposures": universe_floor,
        "exposure_universe": universe_floor,
        "factor_returns": 1,
        "factor_covariance": 1,
        "specific_returns": universe_floor,
        "specific_return_universe": universe_floor,
        "specific_risk": universe_floor,
        "specific_risk_universe": universe_floor,
    }
    evidence: dict[str, dict[str, Any]] = {}
    for artifact, minimum in minimums.items():
        actual = int(counts.get(artifact) or 0)
        evidence[artifact] = {
            "required": True,
            "present": actual >= minimum,
            "actual": actual,
            "minimum": minimum,
        }
        if actual < minimum:
            code = "output_empty" if actual == 0 else "output_below_floor"
            raise RiskModelOutputContractError(code, artifact, actual, minimum)
    return evidence


def _aggregate_daily_output_contracts(
    results: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    aggregated: dict[str, dict[str, Any]] = {}
    for result in results:
        if result.get("ok") is not True:
            continue
        artifacts = result.get("required_artifacts") or {}
        for name, evidence in artifacts.items():
            current = aggregated.setdefault(
                str(name),
                {"required": True, "present": True, "actual": 0, "minimum": 0},
            )
            current["actual"] += int(evidence.get("actual") or 0)
            current["minimum"] += int(evidence.get("minimum") or 0)
            current["present"] = bool(current["present"] and evidence.get("present") is True)
    return aggregated



def _float_or_zero(value: Any) -> float:
    try:
        return 0.0 if value is None else float(value)
    except (TypeError, ValueError):
        return 0.0



def _date_or_raise(value: date | str, name: str) -> date:
    parsed = pit_data_repository.date_value(value)
    if parsed is None:
        raise ValueError(f"invalid {name}: {value}")
    return parsed


__all__ = [
    "RISK_MODEL_DAILY_GROUP",
    "RISK_MODEL_FACTOR_RETURN_HISTORY_DAYS",
    "RISK_MODEL_SPECIFIC_RETURN_HISTORY_DAYS",
    "assemble_estimation_panel",
    "assemble_style_exposures",
    "estimate_cross_section_factor_returns",
    "run_risk_model_daily_backfill",
    "run_risk_model_bulk_backfill",
    "evaluate_risk_model_validation_window",
    "evaluate_risk_model_validation_segments",
    "prepare_risk_model_daily_units",
    "_claim_risk_model_daily_units",
    "_next_trade_date",
    "_cumulative_style_returns",
    "_style_correlation_matrix",
    "_covariance_bias_test",
    "_is_insufficient_covariance_error",
    "_process_daily_unit",
    "_float_or_zero",
    "_date_or_raise",
]

# ── 底部 sibling 交叉 import(破三向环:各 part defs 全在前、此处才引;详见 facade docstring)──
from src.services.factor.risk_model_service_parts.persist import (  # noqa: E402
    _persisted_exposure_panel,
    _bulk_persist_style_exposures,
    _persist_risk_forecast_from_history,
    persist_factor_returns,
    persist_factor_covariance_forecast,
    persist_specific_risk_chunked,
    _specific_returns_from_persisted,
    _cached_bulk_exposure_results,
    _persist_bulk_exposure_panel,
)
from src.services.factor.risk_model_service_parts.bulk import (  # noqa: E402
    _BulkRiskBatchContext,
    assemble_daily_style_exposures_chunked,
    preload_bulk_estimation_panel_store,
)
