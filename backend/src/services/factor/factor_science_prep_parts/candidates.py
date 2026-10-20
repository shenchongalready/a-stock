"""factor_science_prep_service 拆分 · candidates(GOD-FILE-SPLIT-001 B3 纯移零逻辑改)。"""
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


def _calibration_candidates(limit: int) -> list[PrepCandidate]:
    out = [PrepCandidate(factor_id=factor_id, family="composite_dimension", min_warmup_bars=60) for factor_id in COMPOSITE_FACTOR_IDS]
    zoo = sorted(
        [
            definition
            for definition in list_factors(guard_status="pass")
            if set(definition.columns_required).issubset(FAST_CALIBRATION_COLUMNS)
        ],
        key=lambda item: (item.min_warmup_bars, item.zoo, item.id),
    )
    out.extend(
        PrepCandidate(
            factor_id=definition.id,
            family=f"zoo:{definition.zoo}",
            definition=definition,
            min_warmup_bars=definition.min_warmup_bars,
        )
        for definition in zoo
    )
    return out[:limit]


def _candidate_from_id(factor_id: str) -> PrepCandidate:
    if factor_id in COMPOSITE_FACTOR_IDS:
        return PrepCandidate(factor_id=factor_id, family="composite_dimension", min_warmup_bars=60)
    definition = get_factor(factor_id)
    return PrepCandidate(
        factor_id=definition.id,
        family=f"zoo:{definition.zoo}",
        definition=definition,
        min_warmup_bars=definition.min_warmup_bars,
    )


def _calendar(start: date, end: date, *, warmup: int, horizon: int) -> dict[str, Any]:
    pre_start = start - timedelta(days=max(warmup * 3, 400))
    post_end = end + timedelta(days=max(horizon * 3, 90))
    open_days = risk_model_repository.open_trade_dates(start_date=pre_start, end_date=post_end)
    if not open_days:
        raise ValueError("trade calendar returned no open days")
    index = {day: idx for idx, day in enumerate(open_days)}
    first_idx = min(idx for day, idx in index.items() if day >= start)
    last_idx = max(idx for day, idx in index.items() if day <= end)
    load_start = open_days[max(0, first_idx - max(int(warmup), 1) - 5)]
    load_end = open_days[min(len(open_days) - 1, last_idx + max(int(horizon), 1) + 5)]
    return {"open_days": open_days, "load_start": load_start, "load_end": load_end}


def _candidate_universe(eval_dates: list[date]) -> list[str]:
    if not eval_dates:
        return []
    quote_rows = fetch_all(
        """
        SELECT DISTINCT trade_date, ts_code
        FROM ts_daily_quotes
        WHERE trade_date = ANY(:eval_dates)
          AND close > 0
        """,
        {"eval_dates": eval_dates},
    )
    basic_rows = fetch_all(
        """
        SELECT DISTINCT trade_date, ts_code
        FROM ts_daily_basic
        WHERE trade_date = ANY(:eval_dates)
          AND total_mv IS NOT NULL
          AND total_mv > 0
        """,
        {"eval_dates": eval_dates},
    )
    quotes_by_date: dict[date, set[str]] = {}
    basics_by_date: dict[date, set[str]] = {}
    for row in quote_rows:
        trade_date = flexible_date_value(row.get("trade_date"))
        code = str(row.get("ts_code") or "").upper()
        if trade_date is not None and code:
            quotes_by_date.setdefault(trade_date, set()).add(code)
    for row in basic_rows:
        trade_date = flexible_date_value(row.get("trade_date"))
        code = str(row.get("ts_code") or "").upper()
        if trade_date is not None and code:
            basics_by_date.setdefault(trade_date, set()).add(code)
    codes: set[str] = set()
    for trade_date in eval_dates:
        codes.update(quotes_by_date.get(trade_date, set()) & basics_by_date.get(trade_date, set()))
    return sorted(codes)


def _tradable_codes_by_date(eval_dates: list[date], ts_codes: list[str]) -> dict[date, set[str]]:
    out: dict[date, set[str]] = {trade_date: set() for trade_date in eval_dates}
    if not eval_dates or not ts_codes:
        return out
    metadata_rows = fetch_all(
        """
        SELECT ts_code, name, status, list_date
        FROM stock_metadata
        WHERE ts_code = ANY(:ts_codes)
        """,
        {"ts_codes": ts_codes},
    )
    quote_rows = fetch_all(
        """
        SELECT
            ts_code,
            trade_date AS as_of_date,
            trade_date,
            close::double precision AS close,
            pre_close::double precision AS pre_close,
            pct_chg::double precision AS pct_chg,
            amount::double precision AS amount
        FROM ts_daily_quotes
        WHERE ts_code = ANY(:ts_codes)
          AND trade_date = ANY(:eval_dates)
        """,
        {"ts_codes": ts_codes, "eval_dates": eval_dates},
    )
    adv_rows = fetch_all(
        """
        WITH eval_dates AS (
            SELECT UNNEST(CAST(:eval_dates AS date[])) AS as_of_date
        )
        SELECT
            q.ts_code,
            d.as_of_date,
            AVG(q.amount)::double precision AS avg_amount
        FROM eval_dates d
        JOIN ts_daily_quotes q ON q.trade_date <= d.as_of_date
                              AND q.trade_date > d.as_of_date - (CAST(:adv_window_days AS integer) * INTERVAL '1 day')
                              AND q.ts_code = ANY(:ts_codes)
                              AND q.amount IS NOT NULL
        GROUP BY q.ts_code, d.as_of_date
        """,
        {"ts_codes": ts_codes, "eval_dates": eval_dates, "adv_window_days": TRADABLE_ADV_WINDOW_DAYS},
    )
    metadata_by_code = {str(row.get("ts_code") or "").upper(): dict(row) for row in metadata_rows}
    quote_by_key = {
        (flexible_date_value(row.get("as_of_date")), str(row.get("ts_code") or "").upper()): dict(row)
        for row in quote_rows
        if flexible_date_value(row.get("as_of_date")) is not None and row.get("ts_code")
    }
    adv_by_key = {
        (flexible_date_value(row.get("as_of_date")), str(row.get("ts_code") or "").upper()): row.get("avg_amount")
        for row in adv_rows
        if flexible_date_value(row.get("as_of_date")) is not None and row.get("ts_code")
    }
    for trade_date in eval_dates:
        for code in ts_codes:
            normalized_code = str(code).upper()
            row = {
                "ts_code": normalized_code,
                "as_of_date": trade_date,
                **metadata_by_code.get(normalized_code, {}),
                **quote_by_key.get((trade_date, normalized_code), {}),
                "avg_amount": adv_by_key.get((trade_date, normalized_code)),
            }
            status = evaluate_tradable_status(row)
            if status.get("can_enter"):
                out.setdefault(trade_date, set()).add(normalized_code)
    return out


__all__ = [
    "_calibration_candidates",
    "_candidate_from_id",
    "_candidate_universe",
    "_tradable_codes_by_date",
    "_calendar",
]
