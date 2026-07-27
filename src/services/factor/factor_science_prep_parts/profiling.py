"""factor_science_prep_service 拆分 · profiling(GOD-FILE-SPLIT-001 B3 纯移零逻辑改)。"""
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


def _warmup_overlap_report(
    *,
    start_date: date,
    end_date: date,
    window_months: int,
    warmup_bars: int,
    horizon: int,
) -> dict[str, Any]:
    windows = _date_windows(start_date, end_date, months=window_months)
    all_loaded_dates: set[date] = set()
    window_load_days = 0
    for window_start, window_end in windows:
        calendar = _calendar(window_start, window_end, warmup=warmup_bars, horizon=horizon)
        dates = {day for day in calendar["open_days"] if calendar["load_start"] <= day <= calendar["load_end"]}
        window_load_days += len(dates)
        all_loaded_dates.update(dates)
    full_calendar = _calendar(start_date, end_date, warmup=warmup_bars, horizon=horizon)
    full_dates = {day for day in full_calendar["open_days"] if full_calendar["load_start"] <= day <= full_calendar["load_end"]}
    full_count = len(full_dates)
    redundant_days = max(window_load_days - full_count, 0)
    return {
        "window_count": len(windows),
        "warmup_bars": int(warmup_bars),
        "horizon_days": int(horizon),
        "legacy_window_load_days_sum": window_load_days,
        "legacy_window_load_unique_days": len(all_loaded_dates),
        "full_history_load_days": full_count,
        "redundant_window_load_days": redundant_days,
        "legacy_sum_to_full_ratio": factor_mod._round(window_load_days / full_count, 4) if full_count else None,
        "legacy_unique_to_full_ratio": factor_mod._round(len(all_loaded_dates) / full_count, 4) if full_count else None,
    }


def _top_factor_profiles(batch_timings: list[dict[str, Any]], *, limit: int) -> list[dict[str, Any]]:
    profiles: list[dict[str, Any]] = []
    for timing in batch_timings:
        for profile in timing.get("factor_profiles") or []:
            row = dict(profile)
            row["factor_compute_seconds"] = round(float(row.get("factor_compute_seconds") or 0.0), 6)
            row["evaluate_seconds"] = round(float(row.get("evaluate_seconds") or 0.0), 6)
            row["total_profile_seconds"] = round(float(row.get("total_profile_seconds") or row["factor_compute_seconds"] + row["evaluate_seconds"]), 6)
            profiles.append(row)
    return sorted(profiles, key=lambda item: float(item.get("total_profile_seconds") or 0.0), reverse=True)[: max(int(limit), 1)]


def _operator_profile_summary(batch_timings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_operator: dict[str, dict[str, Any]] = {}
    for timing in batch_timings:
        for profile in timing.get("factor_profiles") or []:
            operators = profile.get("operators") or ["unknown"]
            total = float(profile.get("total_profile_seconds") or 0.0)
            compute = float(profile.get("factor_compute_seconds") or 0.0)
            evaluate = float(profile.get("evaluate_seconds") or 0.0)
            for operator in operators:
                bucket = by_operator.setdefault(
                    str(operator),
                    {"operator": str(operator), "factor_count": 0, "total_seconds": 0.0, "factor_compute_seconds": 0.0, "evaluate_seconds": 0.0},
                )
                bucket["factor_count"] += 1
                bucket["total_seconds"] += total
                bucket["factor_compute_seconds"] += compute
                bucket["evaluate_seconds"] += evaluate
    return [
        {
            "operator": item["operator"],
            "factor_count": int(item["factor_count"]),
            "total_seconds": round(float(item["total_seconds"]), 6),
            "factor_compute_seconds": round(float(item["factor_compute_seconds"]), 6),
            "evaluate_seconds": round(float(item["evaluate_seconds"]), 6),
        }
        for item in sorted(by_operator.values(), key=lambda row: float(row["total_seconds"]), reverse=True)
    ]


def _combined_timing(window_timings: list[dict[str, Any]]) -> dict[str, Any]:
    if not window_timings:
        return {}
    load_values = [float(item.get("load_panel_seconds") or 0.0) for item in window_timings]
    compute_values = [float(item.get("compute_and_evaluate_seconds") or 0.0) for item in window_timings]
    heap_values = [float(item.get("python_heap_peak_mb") or 0.0) for item in window_timings]
    rss_values = [float(item.get("rss_peak_mb") or 0.0) for item in window_timings]
    return {
        "load_panel_seconds": round(sum(load_values), 3),
        "load_panel_seconds_avg": round(sum(load_values) / len(load_values), 3),
        "load_panel_seconds_max": round(max(load_values), 3),
        "compute_and_evaluate_seconds_by_window": round(sum(compute_values), 3),
        "python_heap_peak_mb": round(max(heap_values), 2),
        "rss_peak_mb": round(max(rss_values), 2),
        "window_count": len(window_timings),
    }


def _write_audit(*, evidence: list[dict[str, Any]], timing: dict[str, Any], config: dict[str, Any]) -> dict[str, str]:
    AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    json_path = AUDIT_DIR / f"factor-science-001-fs-prep-1-calibration-{stamp}.json"
    csv_path = AUDIT_DIR / f"factor-science-001-fs-prep-1-calibration-{stamp}.csv"
    md_path = AUDIT_DIR / f"factor-science-001-fs-prep-1-calibration-{stamp}.md"
    distribution = {
        "icir": series_distribution(row.get("icir") for row in evidence if row.get("status") == "measured"),
        "t_stat_monthly_nonoverlap": series_distribution(row.get("t_stat_monthly_nonoverlap") for row in evidence if row.get("status") == "measured"),
        "turnover": series_distribution(row.get("avg_monthly_turnover_top_quintile") for row in evidence if row.get("status") == "measured"),
        "samples": series_distribution(row.get("samples") for row in evidence if row.get("status") == "measured"),
    }
    payload = {"config": config, "timing": timing, "distribution": distribution, "evidence": evidence}
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    _write_csv(csv_path, evidence)
    md_path.write_text(_markdown(payload), encoding="utf-8")
    return {"json": str(json_path), "csv": str(csv_path), "markdown": str(md_path)}


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fields = sorted({key for row in rows for key in row})
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _markdown(payload: dict[str, Any]) -> str:
    cfg = payload["config"]
    timing = payload["timing"]
    distribution = payload["distribution"]
    lines = [
        "# FACTOR-SCIENCE-001 FS-PREP-1 Calibration",
        "",
        "Scope: calibration and ETA only. No factor admission/rejection decision is made, no factor snapshot warehouse is written, and production scoring is unchanged.",
        "",
        "## Batch",
        "",
        f"- Window: {cfg['window_start']}..{cfg['window_end']}",
        f"- Factors: {', '.join(cfg['factor_ids'])}",
        f"- Horizons: {', '.join(str(item) for item in cfg['horizons'])}",
        f"- Factor batch size: {cfg.get('factor_batch_size')}",
        f"- Factor batches claimed: {cfg.get('factor_batch_count')}",
        f"- Window load reused across batches: {cfg.get('window_load_reused')}",
        f"- Architecture: {cfg.get('architecture')}",
        f"- Full-history load once per worker: {cfg.get('full_history_load_once_per_worker')}",
        f"- Eval dates: {len(cfg['eval_dates'])}",
        f"- Universe mode: {cfg.get('universe_mode')}",
        f"- Selected universe after QC-4: {cfg['selected_universe']} / candidate universe before QC-4={cfg.get('candidate_universe_before_qc4')}",
        f"- max_symbols: {cfg['max_symbols']} (`0` means full QC-4 tradable universe)",
        f"- Raw panel rows fetched: {cfg['rows_fetched']}",
        f"- Tradable counts by eval date: `{json.dumps(cfg.get('tradable_counts_by_date'), ensure_ascii=False)}`",
        "",
        "## Timing",
        "",
        f"- Load panel: {timing.get('load_panel_seconds')}s",
        f"- Compute + evaluate: {timing.get('compute_and_evaluate_seconds')}s",
        f"- Total: {timing.get('total_seconds')}s",
        f"- Python heap peak: {timing.get('python_heap_peak_mb')} MB",
        f"- RSS peak: {timing.get('rss_peak_mb')} MB",
        f"- Batch timings: `{json.dumps(cfg.get('batch_timings'), ensure_ascii=False)}`",
        f"- Warmup overlap: `{json.dumps(cfg.get('warmup_overlap'), ensure_ascii=False)}`",
        f"- Top factor profiles: `{json.dumps(cfg.get('top_factor_profiles'), ensure_ascii=False)}`",
        f"- Operator profile summary: `{json.dumps(cfg.get('operator_profile_summary'), ensure_ascii=False)}`",
        "",
        "## Distribution",
        "",
    ]
    for key, value in distribution.items():
        lines.append(f"- {key}: `{json.dumps(value, ensure_ascii=False)}`")
    lines.extend(
        [
            "",
            "## Notes",
            "",
            "- The calibration uses full QC-4 tradable universe when `max_symbols=0`, monthly non-overlapping evaluation dates, RM-full neutralization through `evaluate_factor_panel`, and qfq close forward returns.",
            "- Composite dimensions replay PIT: fundamentals are announcement-gated (`ann_date <= as_of`), price dimensions use raw daily panels, and missing data stays missing rather than being fabricated.",
            "- The full run must run IS/OOS windows and lock zoo factor direction from IS Rank IC before reporting final evidence.",
        ]
    )
    return "\n".join(lines) + "\n"


__all__ = [
    "_warmup_overlap_report",
    "_top_factor_profiles",
    "_operator_profile_summary",
    "_combined_timing",
    "_write_audit",
    "_write_csv",
    "_markdown",
]

# ── 底部 sibling 交叉 import(破环:各 part defs 全在前) ──
from src.services.factor.factor_science_prep_parts.candidates import _calendar  # noqa: E402
from src.services.factor.factor_science_prep_parts.orchestration import _date_windows  # noqa: E402
