"""factor_science_prep_service 拆分 · _shared(GOD-FILE-SPLIT-001 B3 纯移零逻辑改)。"""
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


FS_PREP_TASK_TYPE = "factor_science.fs_prep1_calibration"
FS_PREP_GROUP_PREFIX = "factor-science:prep1"
STYLE_FACTORS = tuple(risk_cfg.RISK_MODEL_CNE5_STYLE_FACTORS)
DEFAULT_HORIZONS = (20,)
FULL_HORIZONS = (5, 10, 20, 60)
FULL_START = date(2021, 1, 4)
FULL_END = date(2026, 6, 16)
AUDIT_DIR = Path("reports/governance")
FAST_CALIBRATION_COLUMNS = {"open", "high", "low", "close", "volume", "amount", "vwap", "returns"}
COMPOSITE_FACTOR_IDS = (
    "valuation",
    "quality",
    "growth",
    "leverage",
    "momentum",
    "liquidity",
    "event",
    "dividend_adjustment",
    "data_quality",
)
FULL_HISTORY_FACTOR_VALUE_CHUNK_SIZE = 10


@dataclass(frozen=True)
class PrepCalibrationConfig:
    window_start: date = date(2024, 1, 1)
    window_end: date = date(2024, 6, 30)
    factor_count: int = 40
    max_symbols: int = 0
    horizons: tuple[int, ...] = DEFAULT_HORIZONS
    min_samples_per_date: int = 50
    factor_batch_size: int = 40
    window_months: int = 6
    workers: int = 1
    run_label: str | None = None
    architecture: str = "full_history"


@dataclass(frozen=True)
class PrepCandidate:
    factor_id: str
    family: str
    definition: FactorDefinition | None = None
    min_warmup_bars: int = 1


@dataclass(frozen=True)
class PrepWindowContext:
    window_start: date
    window_end: date
    horizons: tuple[int, ...]
    eval_dates: list[date]
    universe: list[str]
    candidate_universe_count: int
    tradable_by_date: dict[date, set[str]]
    rows_fetched: int
    panel: dict[str, pd.DataFrame]
    market_meta: dict[tuple[date, str], dict[str, Any]]
    exposures: dict[tuple[date, str], dict[str, float]]
    composite_frames: dict[str, pd.DataFrame]
    eval_bases_by_horizon: dict[int, dict[date, dict[str, Any]]]
    load_timing: dict[str, Any]


def _insufficient(candidate: PrepCandidate, horizon: int, reason: str, samples: int) -> dict[str, Any]:
    return {
        "factor_id": candidate.factor_id,
        "family": candidate.family,
        "split": "calibration",
        "horizon_days": horizon,
        "status": "insufficient",
        "samples": samples,
        "dates": 0,
        "reason": reason,
    }


def _metadata(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _finite(value: Any) -> bool:
    if value is None:
        return False
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(parsed)


def _mul(value: Any, factor: float) -> float | None:
    if not _finite(value):
        return None
    return float(value) * float(factor)


def _frame_value(frame: pd.DataFrame, trade_date: date, ts_code: str) -> float | None:
    if frame.empty or trade_date not in frame.index or ts_code not in frame.columns:
        return None
    value = frame.at[trade_date, ts_code]
    return float(value) if _finite(value) else None


def _as_pct(value: Any) -> float | None:
    if not _finite(value):
        return None
    return float(value) * 100.0


def _rss_peak_mb() -> float:
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # Linux reports KB, macOS reports bytes.
    return round(float(usage) / (1024.0 if usage > 10_000_000 else 1.0) / 1024.0, 2)


__all__ = [
    "PrepCalibrationConfig",
    "PrepCandidate",
    "PrepWindowContext",
    "_finite",
    "_metadata",
    "_mul",
    "_frame_value",
    "_as_pct",
    "_rss_peak_mb",
    "_insufficient",
    "FS_PREP_TASK_TYPE",
    "FS_PREP_GROUP_PREFIX",
    "STYLE_FACTORS",
    "DEFAULT_HORIZONS",
    "FULL_HORIZONS",
    "FULL_START",
    "FULL_END",
    "AUDIT_DIR",
    "FAST_CALIBRATION_COLUMNS",
    "COMPOSITE_FACTOR_IDS",
    "FULL_HISTORY_FACTOR_VALUE_CHUNK_SIZE",
]
