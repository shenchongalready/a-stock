"""factor_science_prep_service 拆分 · orchestration(GOD-FILE-SPLIT-001 B3 纯移零逻辑改)。"""
from __future__ import annotations

import csv
import ast
import importlib
import inspect
import json
import math
import multiprocessing
import resource
import time
import tracemalloc
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import numpy as np
from sqlalchemy import text

from src.config import factor_anchors as anchors
from src.config import risk_model_config as risk_cfg
from src.infrastructure.postgres import dispose_engine, fetch_all, session_scope
from src.quant.factor_evaluation import evaluate_factor_panel
from src.quant.factor_science_prep import (
    factor_batches,
    monthly_non_overlapping_dates,
    non_overlapping_t_stat,
    series_distribution,
    top_quintile_turnover,
)
from src.quant.factors import evaluate_factor, get_factor, list_factors
from src.quant.factors.registry import FactorDefinition
from src.repositories import risk_model_repository
from src.services.data_sync.data_sync_unit_service import (
    claim_sync_units,
    heartbeat_units,
    mark_unit_failed,
    mark_unit_ok,
    prepare_sync_units,
    unit_status_counts,
)
from src.services.factor import factor_service as factor_mod
from src.services.data_sync.task_run_service import (
    create_task_run,
    mark_task_failed,
    mark_task_running,
    mark_task_succeeded,
    update_task_progress,
)
from src.services.market.tradable_universe_service import TRADABLE_ADV_WINDOW_DAYS, evaluate_tradable_status
from src.utils.dates import flexible_date_value


from src.services.factor.factor_science_prep_parts._shared import *  # noqa: F401,F403

_FS_PREP_DB_LOCK = multiprocessing.Lock()
_FS_PREP_SHARED_CONTEXT: PrepWindowContext | None = None


def run_fs_prep1_calibration(config: PrepCalibrationConfig | None = None) -> dict[str, Any]:
    global _FS_PREP_SHARED_CONTEXT
    config = config or PrepCalibrationConfig()
    run_label = config.run_label or datetime.now().strftime("%Y%m%d%H%M%S")
    group_key = f"{FS_PREP_GROUP_PREFIX}:calibration:{run_label}"
    task = create_task_run(
        task_type=FS_PREP_TASK_TYPE,
        payload={
            "window_start": config.window_start.isoformat(),
            "window_end": config.window_end.isoformat(),
            "factor_count": config.factor_count,
            "factor_batch_size": config.factor_batch_size,
            "window_months": config.window_months,
            "workers": config.workers,
            "max_symbols": config.max_symbols,
            "horizons": list(config.horizons),
            "architecture": config.architecture,
            "mode": "calibration",
        },
        idempotency_key=group_key,
        timeout_seconds=7200,
    )
    task_id = int(task["id"])
    mark_task_running(task_id, stage="preparing_units")
    candidates = _calibration_candidates(max(int(config.factor_count), 1))
    units = _unit_plan(
        group_key=group_key,
        factor_ids=[candidate.factor_id for candidate in candidates],
        window_start=config.window_start,
        window_end=config.window_end,
        horizons=config.horizons,
        max_symbols=config.max_symbols,
        factor_batch_size=config.factor_batch_size,
        window_months=config.window_months,
        architecture=config.architecture,
    )
    prepared = prepare_sync_units(group_key=group_key, units=units, task_run_id=task_id)
    update_task_progress(task_id, stage="running_calibration", progress_current=0, progress_total=len(units))
    claimed = claim_sync_units(group_key=group_key, limit=max(len(units), 1), task_run_id=task_id)
    if not claimed:
        result = {"group_key": group_key, "prepared": prepared, "counts": unit_status_counts(group_key), "note": "no units claimed"}
        mark_task_succeeded(task_id, result=result)
        return result

    started = time.perf_counter()
    try:
        architecture = _normalized_architecture(config.architecture)
        if architecture == "full_history":
            group_results = _process_full_history_units(
                claimed,
                candidates=candidates,
                config=config,
                min_samples_per_date=config.min_samples_per_date,
                workers=config.workers,
                task_id=task_id,
            )
        else:
            window_groups = _group_units_by_window(claimed)
            group_results = _process_window_groups(
                window_groups,
                candidates=candidates,
                min_samples_per_date=config.min_samples_per_date,
                workers=config.workers,
                task_id=task_id,
            )
        evidence: list[dict[str, Any]] = [row for group in group_results for row in group["evidence"]]
        batch_timings: list[dict[str, Any]] = [row for group in group_results for row in group["batch_timings"]]
        load_timings = [group["timing"] for group in group_results]
        architecture = _normalized_architecture(config.architecture)
        timing = _combined_timing(load_timings)
        timing["compute_and_evaluate_seconds"] = round(sum(float(item.get("compute_and_evaluate_seconds") or 0.0) for item in batch_timings), 3)
        timing["total_seconds"] = round(time.perf_counter() - started, 3)
        timing["workers"] = max(int(config.workers), 1)
        report = _write_audit(
            evidence=evidence,
            timing=timing,
            config={
                "window_start": config.window_start.isoformat(),
                "window_end": config.window_end.isoformat(),
                "factor_ids": sorted({str(row["factor_id"]) for row in evidence if row.get("horizon_days") == (config.horizons or DEFAULT_HORIZONS)[0]}),
                "horizons": list(config.horizons),
                "max_symbols": config.max_symbols,
                "factor_batch_size": config.factor_batch_size,
                "factor_batch_count": len(claimed),
                "window_months": config.window_months,
                "window_count": len(_date_windows(config.window_start, config.window_end, months=config.window_months)),
                "workers": max(int(config.workers), 1),
                "architecture": architecture,
                "window_load_reused": architecture == "window",
                "full_history_load_once_per_worker": architecture == "full_history",
                "universe_mode": "qc4_full_tradable" if config.max_symbols <= 0 else "qc4_tradable_capped_calibration",
                "eval_dates": sorted({item for group in group_results for item in group["eval_dates"]}),
                "rows_fetched": _total_rows_fetched(group_results, architecture=architecture),
                "selected_universe": max((int(group["selected_universe"]) for group in group_results), default=0),
                "mode": "calibration_eta_only",
                "candidate_universe_before_qc4": max((int(group["candidate_universe_count"]) for group in group_results), default=0),
                "tradable_counts_by_date": {
                    key: value
                    for group in group_results
                    for key, value in group["tradable_counts_by_date"].items()
                },
                "batch_timings": batch_timings,
                "top_factor_profiles": _top_factor_profiles(batch_timings, limit=20),
                "operator_profile_summary": _operator_profile_summary(batch_timings),
                "window_timings": load_timings,
                "warmup_overlap": _warmup_overlap_report(
                    start_date=config.window_start,
                    end_date=config.window_end,
                    window_months=config.window_months,
                    warmup_bars=max((candidate.min_warmup_bars for candidate in candidates), default=1),
                    horizon=max(config.horizons or DEFAULT_HORIZONS),
                ),
            },
        )
        update_task_progress(task_id, stage="done", progress_current=len(claimed), progress_total=len(claimed))
        final = {
            "task_run_id": task_id,
            "group_key": group_key,
            "prepared": prepared,
            "counts": unit_status_counts(group_key),
            "rows_fetched": _total_rows_fetched(group_results, architecture=architecture),
            "evidence": evidence,
            "timing": timing,
            "audit_paths": report,
            "eta": _eta(
                load_seconds=float(timing.get("load_panel_seconds_avg") or timing.get("load_panel_seconds") or 0.0),
                compute_seconds=float(timing.get("compute_and_evaluate_seconds") or 0.0),
                calibration_factor_count=len({row.get("factor_id") for row in evidence}),
                calibration_months=sum(int(group["eval_date_count"]) for group in group_results),
                workers=max(int(config.workers), 1),
            ),
        }
        mark_task_succeeded(task_id, result=_task_result(final))
        _FS_PREP_SHARED_CONTEXT = None
        return final
    except BaseException as exc:
        _FS_PREP_SHARED_CONTEXT = None
        mark_task_failed(task_id, error_code=type(exc).__name__[:80], error_summary=str(exc), result={"group_key": group_key})
        raise


def _unit_plan(
    *,
    group_key: str,
    factor_ids: list[str],
    window_start: date,
    window_end: date,
    horizons: tuple[int, ...],
    max_symbols: int,
    factor_batch_size: int,
    window_months: int,
    architecture: str = "full_history",
) -> list[dict[str, Any]]:
    batches = factor_batches(factor_ids, batch_size=max(int(factor_batch_size), 1))
    units: list[dict[str, Any]] = []
    if _normalized_architecture(architecture) == "full_history":
        window_key = f"{window_start.isoformat()}_{window_end.isoformat()}"
        for batch_idx, batch in enumerate(batches, start=1):
            units.append(
                {
                    "dataset": "factor_science_evidence",
                    "provider": "local",
                    "entity_type": "factor_batch",
                    "entity_id": f"full-history-{window_key}-batch-{batch_idx:04d}",
                    "window_start": window_start,
                    "window_end": window_end,
                    "idempotency_key": f"{group_key}:full-history:{window_key}:batch-{batch_idx:04d}",
                    "metadata": {
                        "factor_ids": batch,
                        "horizons": list(horizons),
                        "max_symbols": max_symbols,
                        "window_index": 1,
                        "batch_index": batch_idx,
                        "architecture": "full_history",
                    },
                    "max_attempts": 1,
                }
            )
        return units
    for window_idx, (unit_start, unit_end) in enumerate(_date_windows(window_start, window_end, months=window_months), start=1):
        window_key = f"{unit_start.isoformat()}_{unit_end.isoformat()}"
        for batch_idx, batch in enumerate(batches, start=1):
            units.append(
                {
                    "dataset": "factor_science_evidence",
                    "provider": "local",
                    "entity_type": "factor_batch",
                    "entity_id": f"window-{window_idx:03d}-{window_key}-batch-{batch_idx:04d}",
                    "window_start": unit_start,
                    "window_end": unit_end,
                    "idempotency_key": f"{group_key}:window-{window_idx:03d}:{window_key}:batch-{batch_idx:04d}",
                    "metadata": {
                        "factor_ids": batch,
                        "horizons": list(horizons),
                        "max_symbols": max_symbols,
                        "window_index": window_idx,
                        "batch_index": batch_idx,
                        "architecture": "window",
                    },
                    "max_attempts": 1,
                }
            )
    return units


def _process_window_groups(
    window_groups: list[dict[str, Any]],
    *,
    candidates: list[PrepCandidate],
    min_samples_per_date: int,
    workers: int,
    task_id: int,
) -> list[dict[str, Any]]:
    parsed_workers = max(int(workers), 1)
    if parsed_workers <= 1 or len(window_groups) <= 1:
        results: list[dict[str, Any]] = []
        for index, group in enumerate(window_groups, start=1):
            update_task_progress(task_id, stage="running_calibration", progress_current=index - 1, progress_total=len(window_groups))
            result = _process_window_group(group, candidates=candidates, min_samples_per_date=min_samples_per_date)
            _mark_window_units_ok(group, result)
            results.append(result)
        return results

    results_by_key: dict[str, dict[str, Any]] = {}
    context = multiprocessing.get_context("fork")
    with ProcessPoolExecutor(max_workers=parsed_workers, mp_context=context) as executor:
        futures = {
            executor.submit(_process_window_group_in_child, group, candidates, min_samples_per_date): group
            for group in window_groups
        }
        completed = 0
        for future in as_completed(futures):
            group = futures[future]
            try:
                result = future.result()
                _mark_window_units_ok(group, result)
                results_by_key[str(group["key"])] = result
            except BaseException as exc:
                for unit in group["units"]:
                    mark_unit_failed(int(unit["id"]), error_code=type(exc).__name__[:80], error_summary=str(exc)[:1000])
                raise
            completed += 1
            update_task_progress(task_id, stage="running_calibration", progress_current=completed, progress_total=len(window_groups))
    return [results_by_key[str(group["key"])] for group in window_groups if str(group["key"]) in results_by_key]


def _process_full_history_units(
    units: list[dict[str, Any]],
    *,
    candidates: list[PrepCandidate],
    config: PrepCalibrationConfig,
    min_samples_per_date: int,
    workers: int,
    task_id: int,
) -> list[dict[str, Any]]:
    global _FS_PREP_SHARED_CONTEXT
    parsed_workers = max(int(workers), 1)
    sorted_units = sorted(units, key=lambda unit: int(_metadata(unit.get("metadata")).get("batch_index") or 0))
    global_warmup = max((candidate.min_warmup_bars for candidate in candidates), default=1)
    report_windows = _date_windows(config.window_start, config.window_end, months=config.window_months)
    update_task_progress(task_id, stage="building_full_history_context", progress_current=0, progress_total=len(sorted_units))
    shared_context = _build_window_context(
        candidates=[],
        window_start=config.window_start,
        window_end=config.window_end,
        horizons=config.horizons,
        max_symbols=config.max_symbols,
        heartbeat_unit_ids=[int(unit["id"]) for unit in sorted_units],
        warmup_bars=global_warmup,
    )
    _FS_PREP_SHARED_CONTEXT = shared_context

    if parsed_workers <= 1 or len(sorted_units) <= 1:
        results: list[dict[str, Any]] = []
        for index, unit in enumerate(sorted_units, start=1):
            update_task_progress(task_id, stage="running_calibration", progress_current=index - 1, progress_total=len(sorted_units))
            result = _process_full_history_shard(
                [unit],
                window_start=config.window_start,
                window_end=config.window_end,
                horizons=config.horizons,
                max_symbols=config.max_symbols,
                min_samples_per_date=min_samples_per_date,
                report_windows=report_windows,
                warmup_bars=global_warmup,
                context=shared_context,
            )
            _mark_full_history_units_ok(result)
            results.append(result)
        return _attach_shared_context_timing(results, shared_context)

    results_by_key: dict[str, dict[str, Any]] = {}
    context = multiprocessing.get_context("fork")
    with ProcessPoolExecutor(max_workers=parsed_workers, mp_context=context) as executor:
        futures = {
            executor.submit(
                _process_full_history_shard_in_child,
                [unit],
                config.window_start,
                config.window_end,
                config.horizons,
                config.max_symbols,
                min_samples_per_date,
                report_windows,
                global_warmup,
            ): unit
            for unit in sorted_units
        }
        completed = 0
        for future in as_completed(futures):
            unit = futures[future]
            try:
                result = future.result()
                _mark_full_history_units_ok(result)
                results_by_key[str(result["key"])] = result
            except BaseException as exc:
                mark_unit_failed(int(unit["id"]), error_code=type(exc).__name__[:80], error_summary=str(exc)[:1000])
                raise
            completed += 1
            update_task_progress(task_id, stage="running_calibration", progress_current=completed, progress_total=len(sorted_units))
    results = [
        results_by_key[str(_shard_key([unit]))]
        for unit in sorted_units
        if str(_shard_key([unit])) in results_by_key
    ]
    return _attach_shared_context_timing(results, shared_context)


def _process_full_history_shard_in_child(
    shard: list[dict[str, Any]],
    window_start: date,
    window_end: date,
    horizons: tuple[int, ...],
    max_symbols: int,
    min_samples_per_date: int,
    report_windows: list[tuple[date, date]],
    warmup_bars: int,
) -> dict[str, Any]:
    dispose_engine()
    return _process_full_history_shard(
        shard,
        window_start=window_start,
        window_end=window_end,
        horizons=horizons,
        max_symbols=max_symbols,
        min_samples_per_date=min_samples_per_date,
        report_windows=report_windows,
        warmup_bars=warmup_bars,
    )


def _process_full_history_shard(
    shard: list[dict[str, Any]],
    *,
    window_start: date,
    window_end: date,
    horizons: tuple[int, ...],
    max_symbols: int,
    min_samples_per_date: int,
    report_windows: list[tuple[date, date]],
    warmup_bars: int,
    context: PrepWindowContext | None = None,
) -> dict[str, Any]:
    tracemalloc.start()
    try:
        unit_ids = [int(unit["id"]) for unit in shard]
        shared = context is not None or _FS_PREP_SHARED_CONTEXT is not None
        if context is None:
            context = _FS_PREP_SHARED_CONTEXT
        if context is None:
            context = _build_window_context(
                candidates=[],
                window_start=window_start,
                window_end=window_end,
                horizons=horizons,
                max_symbols=max_symbols,
                heartbeat_unit_ids=unit_ids,
                warmup_bars=warmup_bars,
            )
            shared = False
        evidence: list[dict[str, Any]] = []
        batch_timings: list[dict[str, Any]] = []
        for unit in shard:
            unit_result = _process_full_history_unit(
                unit,
                context=context,
                min_samples_per_date=min_samples_per_date,
                report_windows=report_windows,
            )
            evidence.extend(unit_result["evidence"])
            batch_timings.append(unit_result["timing"])
            heartbeat_units(unit_ids)
        _, peak_heap = tracemalloc.get_traced_memory()
        timing = {"load_panel_seconds": 0.0, "shared_context_reused": True} if shared else dict(context.load_timing)
        timing["compute_and_evaluate_seconds"] = round(sum(float(item.get("compute_and_evaluate_seconds") or 0.0) for item in batch_timings), 3)
        timing["python_heap_peak_mb"] = round(peak_heap / 1024 / 1024, 2)
        timing["rss_peak_mb"] = _rss_peak_mb()
        return {
            "key": _shard_key(shard),
            "units": [
                {"id": int(unit["id"]), "factor_ids": [str(item) for item in _metadata(unit.get("metadata")).get("factor_ids", [])]}
                for unit in shard
            ],
            "window_start": context.window_start.isoformat(),
            "window_end": context.window_end.isoformat(),
            "eval_dates": [item.isoformat() for item in context.eval_dates],
            "eval_date_count": len(context.eval_dates),
            "selected_universe": len(context.universe),
            "candidate_universe_count": context.candidate_universe_count,
            "tradable_counts_by_date": {day.isoformat(): len(codes) for day, codes in context.tradable_by_date.items()},
            "rows_fetched": context.rows_fetched,
            "shared_context_reused": shared,
            "evidence": evidence,
            "batch_timings": batch_timings,
            "timing": timing,
        }
    finally:
        if tracemalloc.is_tracing():
            tracemalloc.stop()


def _process_full_history_unit(
    unit: dict[str, Any],
    *,
    context: PrepWindowContext,
    min_samples_per_date: int,
    report_windows: list[tuple[date, date]],
) -> dict[str, Any]:
    metadata = _metadata(unit.get("metadata"))
    factor_ids = [str(item) for item in metadata.get("factor_ids", [])]
    horizons = tuple(int(item) for item in metadata.get("horizons", context.horizons or DEFAULT_HORIZONS))
    candidates = [_candidate_from_id(factor_id) for factor_id in factor_ids]
    eval_dates_by_window = {
        (window_start, window_end): [day for day in context.eval_dates if window_start <= day <= window_end]
        for window_start, window_end in report_windows
    }
    t_compute = time.perf_counter()
    evidence: list[dict[str, Any]] = []
    factor_profiles: dict[str, dict[str, Any]] = {
        candidate.factor_id: {
            "factor_id": candidate.factor_id,
            "family": candidate.family,
            "operators": _factor_operator_names(candidate),
            "factor_compute_seconds": 0.0,
            "evaluate_seconds": 0.0,
        }
        for candidate in candidates
    }
    factor_heap_current = factor_heap_peak = 0
    for candidate_chunk in _candidate_chunks(candidates, size=FULL_HISTORY_FACTOR_VALUE_CHUNK_SIZE):
        factor_values_by_id = {}
        for candidate in candidate_chunk:
            t_factor = time.perf_counter()
            factor_values_by_id[candidate.factor_id] = _candidate_values(
                candidate,
                panel=context.panel,
                composite_frames=context.composite_frames,
            )
            factor_profiles[candidate.factor_id]["factor_compute_seconds"] += time.perf_counter() - t_factor
        if tracemalloc.is_tracing():
            current, peak = tracemalloc.get_traced_memory()
            factor_heap_current = max(factor_heap_current, current)
            factor_heap_peak = max(factor_heap_peak, peak)
        for window_start, window_end in report_windows:
            window_eval_dates = eval_dates_by_window[(window_start, window_end)]
            for horizon in horizons:
                t_eval = time.perf_counter()
                rows = _evaluate_candidates_batch(
                    candidate_chunk,
                    factor_values_by_id=factor_values_by_id,
                    panel=context.panel,
                    meta=context.market_meta,
                    exposures=context.exposures,
                    eval_dates=window_eval_dates,
                    horizon=horizon,
                    tradable_by_date=context.tradable_by_date,
                    min_samples_per_date=min_samples_per_date,
                    eval_base_by_date=context.eval_bases_by_horizon.get(horizon),
                )
                elapsed_eval = time.perf_counter() - t_eval
                if candidate_chunk:
                    allocated = elapsed_eval / len(candidate_chunk)
                    for candidate in candidate_chunk:
                        factor_profiles[candidate.factor_id]["evaluate_seconds"] += allocated
                for row in rows:
                    enriched = dict(row)
                    enriched["window_start"] = window_start.isoformat()
                    enriched["window_end"] = window_end.isoformat()
                    evidence.append(enriched)
        del factor_values_by_id
    after_heap_current = after_heap_peak = 0
    if tracemalloc.is_tracing():
        after_heap_current, after_heap_peak = tracemalloc.get_traced_memory()
    return {
        "evidence": evidence,
        "timing": {
            "factor_ids": factor_ids,
            "compute_and_evaluate_seconds": round(time.perf_counter() - t_compute, 3),
            "factor_values_heap_current_mb": round(factor_heap_current / 1024 / 1024, 2),
            "factor_values_heap_peak_mb": round(factor_heap_peak / 1024 / 1024, 2),
            "after_batch_heap_current_mb": round(after_heap_current / 1024 / 1024, 2),
            "after_batch_heap_peak_mb": round(after_heap_peak / 1024 / 1024, 2),
            "after_batch_rss_peak_mb": _rss_peak_mb(),
            "full_history_warmup_once": True,
            "factor_profiles": [
                {
                    **profile,
                    "factor_compute_seconds": round(float(profile["factor_compute_seconds"]), 6),
                    "evaluate_seconds": round(float(profile["evaluate_seconds"]), 6),
                    "total_profile_seconds": round(
                        float(profile["factor_compute_seconds"]) + float(profile["evaluate_seconds"]),
                        6,
                    ),
                }
                for profile in factor_profiles.values()
            ],
        },
    }


def _candidate_chunks(candidates: list[PrepCandidate], *, size: int) -> list[list[PrepCandidate]]:
    parsed_size = max(int(size), 1)
    return [candidates[index : index + parsed_size] for index in range(0, len(candidates), parsed_size)]


def _mark_full_history_units_ok(result: dict[str, Any]) -> None:
    timings_by_factors = {tuple(item.get("factor_ids") or ()): item for item in result.get("batch_timings", [])}
    evidence = result.get("evidence", [])
    for unit_info in result.get("units", []):
        factors = tuple(str(item) for item in unit_info.get("factor_ids") or ())
        timing = timings_by_factors.get(factors, {})
        mark_unit_ok(
            int(unit_info["id"]),
            rows_fetched=int(result.get("rows_fetched") or 0),
            rows_written=len([row for row in evidence if row.get("factor_id") in factors]),
            metadata={
                "timing": timing,
                "full_history_load_reused_in_worker": True,
                "window_start": result.get("window_start"),
                "window_end": result.get("window_end"),
            },
        )


def _attach_shared_context_timing(results: list[dict[str, Any]], context: PrepWindowContext) -> list[dict[str, Any]]:
    if not results:
        return results
    first = results[0]
    first_timing = dict(first.get("timing") or {})
    compute_seconds = float(first_timing.get("compute_and_evaluate_seconds") or 0.0)
    first_timing.update(context.load_timing)
    first_timing["compute_and_evaluate_seconds"] = round(compute_seconds, 3)
    first_timing["shared_context_built_once_in_parent"] = True
    first["timing"] = first_timing
    for result in results[1:]:
        timing = dict(result.get("timing") or {})
        timing["load_panel_seconds"] = 0.0
        timing["shared_context_built_once_in_parent"] = False
        result["timing"] = timing
    return results


def _shard_units(units: list[dict[str, Any]], workers: int) -> list[list[dict[str, Any]]]:
    shard_count = max(int(workers), 1)
    shards: list[list[dict[str, Any]]] = [[] for _ in range(shard_count)]
    for index, unit in enumerate(units):
        shards[index % shard_count].append(unit)
    return shards


def _shard_key(shard: list[dict[str, Any]]) -> str:
    batch_ids = []
    for unit in shard:
        metadata = _metadata(unit.get("metadata"))
        batch_ids.append(int(metadata.get("batch_index") or 0))
    if not batch_ids:
        return "empty"
    return f"full-history-batches-{min(batch_ids):04d}-{max(batch_ids):04d}"


def _normalized_architecture(value: str | None) -> str:
    parsed = str(value or "full_history").strip().lower().replace("-", "_")
    if parsed in {"window", "window_batch", "legacy_window"}:
        return "window"
    return "full_history"


def _process_window_group_in_child(
    group: dict[str, Any],
    candidates: list[PrepCandidate],
    min_samples_per_date: int,
) -> dict[str, Any]:
    dispose_engine()
    return _process_window_group(group, candidates=candidates, min_samples_per_date=min_samples_per_date)


def _process_window_group(
    group: dict[str, Any],
    *,
    candidates: list[PrepCandidate],
    min_samples_per_date: int,
) -> dict[str, Any]:
    tracemalloc.start()
    try:
        units = list(group["units"])
        context = _build_window_context(
            candidates=candidates,
            window_start=group["window_start"],
            window_end=group["window_end"],
            horizons=group["horizons"],
            max_symbols=group["max_symbols"],
            heartbeat_unit_ids=[int(unit["id"]) for unit in units],
        )
        evidence: list[dict[str, Any]] = []
        batch_timings: list[dict[str, Any]] = []
        for unit in units:
            unit_result = _process_unit(unit, context=context, min_samples_per_date=min_samples_per_date)
            for row in unit_result["evidence"]:
                enriched = dict(row)
                enriched["window_start"] = context.window_start.isoformat()
                enriched["window_end"] = context.window_end.isoformat()
                evidence.append(enriched)
            batch_timings.append(unit_result["timing"])
            heartbeat_units([int(item["id"]) for item in units])
        _, peak_heap = tracemalloc.get_traced_memory()
        timing = dict(context.load_timing)
        timing["compute_and_evaluate_seconds"] = round(sum(float(item.get("compute_and_evaluate_seconds") or 0.0) for item in batch_timings), 3)
        timing["python_heap_peak_mb"] = round(peak_heap / 1024 / 1024, 2)
        timing["rss_peak_mb"] = _rss_peak_mb()
        return {
            "key": group["key"],
            "window_start": context.window_start.isoformat(),
            "window_end": context.window_end.isoformat(),
            "eval_dates": [item.isoformat() for item in context.eval_dates],
            "eval_date_count": len(context.eval_dates),
            "selected_universe": len(context.universe),
            "candidate_universe_count": context.candidate_universe_count,
            "tradable_counts_by_date": {day.isoformat(): len(codes) for day, codes in context.tradable_by_date.items()},
            "rows_fetched": context.rows_fetched,
            "evidence": evidence,
            "batch_timings": batch_timings,
            "timing": timing,
        }
    finally:
        if tracemalloc.is_tracing():
            tracemalloc.stop()


def _mark_window_units_ok(group: dict[str, Any], result: dict[str, Any]) -> None:
    timings_by_factors = {tuple(item.get("factor_ids") or ()): item for item in result.get("batch_timings", [])}
    for unit in group["units"]:
        metadata = _metadata(unit.get("metadata"))
        factors = tuple(str(item) for item in metadata.get("factor_ids", []))
        timing = timings_by_factors.get(factors, {})
        mark_unit_ok(
            int(unit["id"]),
            rows_fetched=int(result.get("rows_fetched") or 0),
            rows_written=len([row for row in result.get("evidence", []) if row.get("factor_id") in factors]),
            metadata={
                "timing": timing,
                "window_load_reused": True,
                "window_start": result.get("window_start"),
                "window_end": result.get("window_end"),
            },
        )


def _group_units_by_window(units: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[date, date, tuple[int, ...], int], list[dict[str, Any]]] = {}
    for unit in units:
        metadata = _metadata(unit.get("metadata"))
        window_start = flexible_date_value(unit.get("window_start"))
        window_end = flexible_date_value(unit.get("window_end"))
        if window_start is None or window_end is None:
            raise ValueError("factor science sync unit missing window bounds")
        horizons = tuple(int(item) for item in metadata.get("horizons", DEFAULT_HORIZONS))
        max_symbols = int(metadata.get("max_symbols") or 0)
        grouped.setdefault((window_start, window_end, horizons, max_symbols), []).append(unit)
    out: list[dict[str, Any]] = []
    for (window_start, window_end, horizons, max_symbols), group_units in sorted(grouped.items(), key=lambda item: (item[0][0], item[0][1])):
        out.append(
            {
                "key": f"{window_start.isoformat()}_{window_end.isoformat()}",
                "window_start": window_start,
                "window_end": window_end,
                "horizons": horizons,
                "max_symbols": max_symbols,
                "units": sorted(group_units, key=lambda unit: str(unit.get("entity_id") or "")),
            }
        )
    return out


def _date_windows(start_date: date, end_date: date, *, months: int) -> list[tuple[date, date]]:
    parsed_months = max(int(months), 1)
    windows: list[tuple[date, date]] = []
    current = start_date
    while current <= end_date:
        month_index = current.month - 1 + parsed_months
        next_year = current.year + month_index // 12
        next_month = month_index % 12 + 1
        next_start = date(next_year, next_month, 1)
        window_end = min(end_date, next_start - timedelta(days=1))
        windows.append((current, window_end))
        current = window_end + timedelta(days=1)
    return windows


def _total_rows_fetched(group_results: list[dict[str, Any]], *, architecture: str) -> int:
    values = [int(group.get("rows_fetched") or 0) for group in group_results]
    if _normalized_architecture(architecture) == "full_history":
        return max(values, default=0)
    return sum(values)


def _build_window_context(
    *,
    candidates: list[PrepCandidate],
    window_start: date,
    window_end: date,
    horizons: tuple[int, ...],
    max_symbols: int,
    heartbeat_unit_ids: list[int],
    warmup_bars: int | None = None,
) -> PrepWindowContext:
    started = time.perf_counter()
    max_warmup = int(warmup_bars) if warmup_bars is not None else max((candidate.min_warmup_bars for candidate in candidates), default=1)
    max_horizon = max(horizons or DEFAULT_HORIZONS)
    calendar = _calendar(window_start, window_end, warmup=max_warmup, horizon=max_horizon)
    eval_dates = monthly_non_overlapping_dates(calendar["open_days"], start=window_start, end=window_end, horizon=max_horizon)
    if not eval_dates:
        raise ValueError("no evaluation dates available for calibration window")
    step_timings: dict[str, float] = {}
    with _FS_PREP_DB_LOCK:
        t_step = time.perf_counter()
        candidate_universe = _candidate_universe(eval_dates)
        step_timings["candidate_universe_seconds"] = round(time.perf_counter() - t_step, 3)
        t_step = time.perf_counter()
        tradable_by_date = _tradable_codes_by_date(eval_dates, candidate_universe)
        step_timings["tradable_seconds"] = round(time.perf_counter() - t_step, 3)
    universe = sorted({code for codes in tradable_by_date.values() for code in codes})
    if max_symbols > 0:
        universe = universe[:max_symbols]
        tradable_by_date = {day: {code for code in codes if code in set(universe)} for day, codes in tradable_by_date.items()}
    heartbeat_units(heartbeat_unit_ids)
    panel_bundle_started = time.perf_counter()
    load_dates = [day for day in calendar["open_days"] if calendar["load_start"] <= day <= calendar["load_end"]]
    panel, market_meta, rows_fetched = _load_market_panel_bundle(
        start_date=calendar["load_start"],
        end_date=calendar["load_end"],
        ts_codes=universe,
        trade_dates=load_dates,
    )
    panel_load_seconds = round(time.perf_counter() - panel_bundle_started, 3)
    t_step = time.perf_counter()
    market_meta.update(_daily_basic_metadata(eval_dates, universe))
    step_timings["daily_basic_metadata_seconds"] = round(time.perf_counter() - t_step, 3)
    t_step = time.perf_counter()
    exposures = _risk_exposure_map(eval_dates, universe)
    step_timings["risk_exposures_seconds"] = round(time.perf_counter() - t_step, 3)
    t_step = time.perf_counter()
    composite_frames = _composite_factor_frames(panel=panel, meta=market_meta, eval_dates=eval_dates, ts_codes=universe)
    step_timings["composite_frames_seconds"] = round(time.perf_counter() - t_step, 3)
    t_step = time.perf_counter()
    eval_bases_by_horizon = _build_eval_bases_by_horizon(
        panel=panel,
        meta=market_meta,
        exposures=exposures,
        eval_dates=eval_dates,
        horizons=horizons,
        tradable_by_date=tradable_by_date,
    )
    step_timings["evaluation_bases_seconds"] = round(time.perf_counter() - t_step, 3)
    # Evaluation bases and composite frames contain all downstream metadata needed by
    # batch processing. Drop the large raw metadata maps from the long-lived context.
    market_meta.clear()
    exposures.clear()
    heartbeat_units(heartbeat_unit_ids)
    current_heap = peak_heap = 0
    if tracemalloc.is_tracing():
        current_heap, peak_heap = tracemalloc.get_traced_memory()
    return PrepWindowContext(
        window_start=window_start,
        window_end=window_end,
        horizons=horizons,
        eval_dates=eval_dates,
        universe=universe,
        candidate_universe_count=len(candidate_universe),
        tradable_by_date=tradable_by_date,
        rows_fetched=rows_fetched,
        panel=panel,
        market_meta=market_meta,
        exposures=exposures,
        composite_frames=composite_frames,
        eval_bases_by_horizon=eval_bases_by_horizon,
        load_timing={
            "load_panel_seconds": round(time.perf_counter() - started, 3),
            "panel_sql_to_frames_seconds": panel_load_seconds,
            "context_step_timings": step_timings,
            "context_heap_current_mb": round(current_heap / 1024 / 1024, 2),
            "context_heap_peak_mb": round(peak_heap / 1024 / 1024, 2),
            "context_rss_peak_mb": _rss_peak_mb(),
        },
    )


def _process_unit(unit: dict[str, Any], *, context: PrepWindowContext, min_samples_per_date: int) -> dict[str, Any]:
    metadata = _metadata(unit.get("metadata"))
    factor_ids = [str(item) for item in metadata.get("factor_ids", [])]
    horizons = tuple(int(item) for item in metadata.get("horizons", context.horizons or DEFAULT_HORIZONS))
    candidates = [_candidate_from_id(factor_id) for factor_id in factor_ids]
    t_compute = time.perf_counter()
    factor_values_by_id = {
        candidate.factor_id: _candidate_values(candidate, panel=context.panel, composite_frames=context.composite_frames)
        for candidate in candidates
    }
    factor_heap_current = factor_heap_peak = 0
    if tracemalloc.is_tracing():
        factor_heap_current, factor_heap_peak = tracemalloc.get_traced_memory()
    evidence = []
    for horizon in horizons:
        evidence.extend(
            _evaluate_candidates_batch(
                candidates,
                factor_values_by_id=factor_values_by_id,
                panel=context.panel,
                meta=context.market_meta,
                exposures=context.exposures,
                eval_dates=context.eval_dates,
                horizon=horizon,
                tradable_by_date=context.tradable_by_date,
                min_samples_per_date=min_samples_per_date,
                eval_base_by_date=context.eval_bases_by_horizon.get(horizon),
            )
        )
    del factor_values_by_id
    after_heap_current = after_heap_peak = 0
    if tracemalloc.is_tracing():
        after_heap_current, after_heap_peak = tracemalloc.get_traced_memory()
    return {
        "evidence": evidence,
        "timing": {
            "factor_ids": factor_ids,
            "compute_and_evaluate_seconds": round(time.perf_counter() - t_compute, 3),
            "factor_values_heap_current_mb": round(factor_heap_current / 1024 / 1024, 2),
            "factor_values_heap_peak_mb": round(factor_heap_peak / 1024 / 1024, 2),
            "after_batch_heap_current_mb": round(after_heap_current / 1024 / 1024, 2),
            "after_batch_heap_peak_mb": round(after_heap_peak / 1024 / 1024, 2),
            "after_batch_rss_peak_mb": _rss_peak_mb(),
        },
    }


def _eta(*, load_seconds: float, compute_seconds: float, calibration_factor_count: int, calibration_months: int, workers: int = 1) -> dict[str, Any]:
    total_factors = len(list_factors()) + 9
    total_months = len(monthly_non_overlapping_dates(risk_model_repository.open_trade_dates(start_date=FULL_START, end_date=FULL_END + timedelta(days=100)), start=FULL_START, end=FULL_END, horizon=20))
    if load_seconds <= 0 or compute_seconds <= 0 or calibration_factor_count <= 0 or calibration_months <= 0:
        seconds = None
        window_count = None
    else:
        window_count = math.ceil(total_months / calibration_months)
        compute_scale = (max(total_factors, 1) / calibration_factor_count) * (max(total_months, 1) / calibration_months)
        effective_workers = max(int(workers), 1)
        seconds = (load_seconds * window_count + compute_seconds * compute_scale) / effective_workers
    return {
        "basis": "window-load-once model: sum(window_load_once) + sum(factor_compute); main horizon only",
        "total_candidate_count": total_factors,
        "total_monthly_dates": total_months,
        "estimated_window_count": window_count,
        "calibration_load_seconds": round(load_seconds, 3),
        "calibration_compute_seconds": round(compute_seconds, 3),
        "workers": max(int(workers), 1),
        "estimated_seconds": None if seconds is None else round(seconds, 1),
        "estimated_hours": None if seconds is None else round(seconds / 3600.0, 2),
    }


def _task_result(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "group_key": result.get("group_key"),
        "counts": result.get("counts"),
        "timing": result.get("timing"),
        "eta": result.get("eta"),
        "audit_paths": result.get("audit_paths"),
    }


__all__ = [
    "run_fs_prep1_calibration",
    "_unit_plan",
    "_process_window_groups",
    "_process_full_history_units",
    "_process_full_history_shard_in_child",
    "_process_full_history_shard",
    "_process_full_history_unit",
    "_process_window_group_in_child",
    "_process_window_group",
    "_process_unit",
    "_mark_full_history_units_ok",
    "_mark_window_units_ok",
    "_attach_shared_context_timing",
    "_shard_units",
    "_shard_key",
    "_normalized_architecture",
    "_group_units_by_window",
    "_date_windows",
    "_build_window_context",
    "_total_rows_fetched",
    "_candidate_chunks",
    "_task_result",
    "_eta",
    "_FS_PREP_DB_LOCK",
    "_FS_PREP_SHARED_CONTEXT",
]

# ── 底部 sibling 交叉 import(破环:各 part defs 全在前) ──
from src.services.factor.factor_science_prep_parts.candidates import _calendar, _calibration_candidates, _candidate_from_id, _candidate_universe, _tradable_codes_by_date  # noqa: E402
from src.services.factor.factor_science_prep_parts.compute import _candidate_values, _evaluate_candidates_batch, _factor_operator_names  # noqa: E402
from src.services.factor.factor_science_prep_parts.market_load import _build_eval_bases_by_horizon, _composite_factor_frames, _daily_basic_metadata, _load_market_panel_bundle, _risk_exposure_map  # noqa: E402
from src.services.factor.factor_science_prep_parts.profiling import _combined_timing, _operator_profile_summary, _top_factor_profiles, _warmup_overlap_report, _write_audit  # noqa: E402
