"""factor_science_prep_service 拆分 · financial(GOD-FILE-SPLIT-001 B3 纯移零逻辑改)。"""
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


def _fundamental_scores(as_of: date, ts_codes: list[str]) -> dict[str, dict[str, float | None]]:
    financial_history = _financial_history_rows("financial_indicators", as_of, ts_codes, limit=9)
    financial = {code: rows[0] for code, rows in financial_history.items() if rows}
    incomes = _financial_history_rows("income_statements", as_of, ts_codes, limit=9)
    balances = _financial_history_rows("balance_sheets", as_of, ts_codes, limit=9)
    cashflows = _financial_history_rows("cashflow_statements", as_of, ts_codes, limit=9)
    out: dict[str, dict[str, float | None]] = {}
    for code in ts_codes:
        fin = financial.get(code) or {}
        income_rows = incomes.get(code, [])
        statement = factor_mod._statement_metrics(fin, income_rows, balances.get(code, []), cashflows.get(code, []))
        quality = statement["quality"]
        leverage = statement["leverage"]
        growth = factor_mod._income_growth(income_rows)
        out[code] = {
            "quality": factor_mod._mean_present(
                [
                    factor_mod._score_higher_better(factor_mod._to_float(quality.get("roe")), best=anchors.QUALITY_ROE.best, worst=anchors.QUALITY_ROE.worst),
                    factor_mod._score_higher_better(factor_mod._to_float(quality.get("grossprofit_margin")), best=anchors.QUALITY_GROSSPROFIT_MARGIN.best, worst=anchors.QUALITY_GROSSPROFIT_MARGIN.worst),
                    factor_mod._score_higher_better(factor_mod._to_float(quality.get("netprofit_margin")), best=anchors.QUALITY_NETPROFIT_MARGIN.best, worst=anchors.QUALITY_NETPROFIT_MARGIN.worst),
                    factor_mod._score_higher_better(factor_mod._to_float(quality.get("ocfps")), best=anchors.QUALITY_OCFPS.best, worst=anchors.QUALITY_OCFPS.worst),
                    factor_mod._score_higher_better(factor_mod._to_float(quality.get("ocf_to_profit")), best=anchors.QUALITY_OCF_TO_PROFIT.best, worst=anchors.QUALITY_OCF_TO_PROFIT.worst),
                    factor_mod._score_higher_better(factor_mod._to_float(quality.get("free_cashflow_margin")), best=anchors.QUALITY_FREE_CASHFLOW_MARGIN.best, worst=anchors.QUALITY_FREE_CASHFLOW_MARGIN.worst),
                ]
            ),
            "growth": factor_mod._mean_present(
                [
                    factor_mod._score_higher_better(factor_mod._to_float(growth.get("revenue_yoy")), best=anchors.GROWTH_REVENUE_YOY.best, worst=anchors.GROWTH_REVENUE_YOY.worst),
                    factor_mod._score_higher_better(factor_mod._to_float(growth.get("net_profit_yoy")), best=anchors.GROWTH_NET_PROFIT_YOY.best, worst=anchors.GROWTH_NET_PROFIT_YOY.worst),
                ]
            ),
            "leverage": factor_mod._mean_present(
                [
                    factor_mod._score_lower_better(factor_mod._to_float(leverage.get("debt_to_assets")), best=anchors.LEVERAGE_DEBT_TO_ASSETS.best, worst=anchors.LEVERAGE_DEBT_TO_ASSETS.worst),
                    factor_mod._score_higher_better(factor_mod._to_float(leverage.get("current_ratio")), best=anchors.LEVERAGE_CURRENT_RATIO.best, worst=anchors.LEVERAGE_CURRENT_RATIO.worst),
                    factor_mod._score_higher_better(factor_mod._to_float(leverage.get("quick_ratio")), best=anchors.LEVERAGE_QUICK_RATIO.best, worst=anchors.LEVERAGE_QUICK_RATIO.worst),
                ]
            ),
        }
    return out


def _latest_financial_rows(table: str, as_of: date, ts_codes: list[str]) -> dict[str, dict[str, Any]]:
    history = _financial_history_rows(table, as_of, ts_codes, limit=9)
    return {code: rows[0] for code, rows in history.items() if rows}


def _financial_history_rows(table: str, as_of: date, ts_codes: list[str], *, limit: int) -> dict[str, list[dict[str, Any]]]:
    _ensure_financial_table(table)
    columns = ", ".join(_financial_columns(table))
    rows = fetch_all(
        f"""
        WITH vintage AS (
            SELECT DISTINCT ON (ts_code, end_date) {columns}
            FROM {table}
            WHERE ts_code = ANY(:ts_codes)
              AND ann_date IS NOT NULL
              AND ann_date <= :as_of
            ORDER BY ts_code, end_date DESC NULLS LAST, ann_date DESC NULLS LAST, COALESCE(update_flag, '') DESC, COALESCE(report_type, '') DESC
        ),
        ranked AS (
            SELECT {columns},
                   ROW_NUMBER() OVER (
                       PARTITION BY ts_code
                       ORDER BY end_date DESC NULLS LAST, ann_date DESC NULLS LAST
                   ) AS rn
            FROM vintage
        )
        SELECT {columns}
        FROM ranked
        WHERE rn <= :limit
        ORDER BY ts_code, end_date DESC NULLS LAST, ann_date DESC NULLS LAST
        """,
        {"ts_codes": ts_codes, "as_of": as_of, "limit": int(limit)},
    )
    out: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        code = str(row.get("ts_code") or "").upper()
        if code:
            out.setdefault(code, []).append(dict(row))
    return out


def _ensure_financial_table(table: str) -> None:
    if table not in {"financial_indicators", "income_statements", "balance_sheets", "cashflow_statements"}:
        raise ValueError(f"unsupported financial table: {table}")


def _financial_columns(table: str) -> tuple[str, ...]:
    columns = {
        "financial_indicators": (
            "ts_code",
            "end_date",
            "ann_date",
            "roe",
            "grossprofit_margin",
            "netprofit_margin",
            "ocfps",
            "debt_to_assets",
            "current_ratio",
            "quick_ratio",
        ),
        "income_statements": (
            "ts_code", "end_date", "ann_date", "total_revenue", "revenue",
            "oper_cost", "operate_profit", "total_profit", "sell_exp", "admin_exp",
            "n_income_attr_p", "n_income",
        ),
        "balance_sheets": (
            "ts_code", "end_date", "ann_date", "total_hldr_eqy_inc_min_int",
            "total_assets", "total_liab",
        ),
        "cashflow_statements": (
            "ts_code", "end_date", "ann_date", "n_cashflow_act",
            "free_cashflow", "depr_fa_coga_dpba",
        ),
    }[table]
    return columns


def _fundamental_vintage_key(as_of: date) -> tuple[Any, ...]:
    rows = fetch_all(
        """
        SELECT 'financial_indicators' AS table_name, MAX(ann_date) AS max_ann_date FROM financial_indicators WHERE ann_date <= :as_of
        UNION ALL
        SELECT 'income_statements' AS table_name, MAX(ann_date) AS max_ann_date FROM income_statements WHERE ann_date <= :as_of
        UNION ALL
        SELECT 'balance_sheets' AS table_name, MAX(ann_date) AS max_ann_date FROM balance_sheets WHERE ann_date <= :as_of
        UNION ALL
        SELECT 'cashflow_statements' AS table_name, MAX(ann_date) AS max_ann_date FROM cashflow_statements WHERE ann_date <= :as_of
        """,
        {"as_of": as_of},
    )
    return tuple((row.get("table_name"), flexible_date_value(row.get("max_ann_date"))) for row in rows)


def _event_scores(as_of: date, ts_codes: list[str]) -> dict[str, float]:
    rows = fetch_all(
        """
        SELECT ts_code, impact_direction, final_confidence
        FROM event_stock_impacts
        WHERE ts_code = ANY(:ts_codes)
          AND created_at::date <= :as_of
          AND created_at::date > CAST(:as_of AS date) - INTERVAL '14 days'
        """,
        {"ts_codes": ts_codes, "as_of": as_of},
    )
    weighted: dict[str, list[float]] = {}
    for row in rows:
        code = str(row.get("ts_code") or "").upper()
        direction = str(row.get("impact_direction") or "").upper()
        confidence = factor_mod._to_float(row.get("final_confidence"))
        if confidence is None:
            confidence = anchors.EVENT_DEFAULT_CONFIDENCE
        base = anchors.EVENT_POSITIVE_SCORE if direction == "POSITIVE" else anchors.EVENT_NEGATIVE_SCORE if direction == "NEGATIVE" else anchors.EVENT_NEUTRAL_SCORE
        weighted.setdefault(code, []).append(base * confidence + anchors.EVENT_NEUTRAL_SCORE * (1 - confidence))
    return {code: sum(values) / len(values) for code, values in weighted.items() if values}


__all__ = [
    "_fundamental_scores",
    "_latest_financial_rows",
    "_financial_history_rows",
    "_ensure_financial_table",
    "_financial_columns",
    "_fundamental_vintage_key",
    "_event_scores",
]
