"""risk_model_repository 拆分 · 因子协方差（covariance upsert/读）（GOD-FILE-SPLIT-001 B1、纯移零逻辑改）。"""
from __future__ import annotations

import json
import math
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import numpy as np
from sqlalchemy import text

from src.config import risk_model_config as risk_cfg
from src.infrastructure.postgres import fetch_all, fetch_val, session_scope
from src.repositories import pit_data_repository
from src.services.account.attribution_input_version_service import (
    FACTOR_COVARIANCE_DOMAIN,
    execute_generation_write,
)
from src.utils.coercion import to_float
from src.repositories.risk_model_repository_parts.helpers import *  # noqa: F401,F403


def upsert_factor_covariance(trade_date: date, covariance_result: dict[str, Any]) -> int:
    payload = [
        {
            "trade_date": trade_date.isoformat(),
            "factor_i": str(row["factor_i"]),
            "factor_j": str(row["factor_j"]),
            "cov": float(row["cov"]),
        }
        for row in covariance_result.get("covariance_rows", [])
        if row.get("cov") is not None
    ]
    if not payload:
        return 0
    return execute_generation_write(
        sql="""
        WITH payload AS (
            SELECT *
            FROM jsonb_to_recordset(CAST(:items AS jsonb)) AS x(
                trade_date date,
                factor_i text,
                factor_j text,
                cov double precision
            )
        )
        INSERT INTO factor_covariance (trade_date, factor_i, factor_j, cov, created_at, updated_at)
        SELECT trade_date, factor_i, factor_j, cov, now(), now()
        FROM payload
        ON CONFLICT (trade_date, factor_i, factor_j)
        DO UPDATE SET cov = EXCLUDED.cov, updated_at = now()
        RETURNING 1
        """,
        params={"items": json.dumps(payload, ensure_ascii=False, default=str)},
        domain=FACTOR_COVARIANCE_DOMAIN,
        data_as_of=trade_date,
        disable_timescale_dml_limit=True,
    )



def factor_covariance_as_of(as_of: date, *, exact: bool = False) -> list[dict[str, Any]]:
    target = _latest_table_date("factor_covariance", as_of, exact=exact)
    if target is None:
        return []
    return fetch_all(
        """
        SELECT trade_date, factor_i, factor_j, cov
        FROM factor_covariance
        WHERE trade_date = :target
        ORDER BY factor_i, factor_j
        """,
        {"target": target},
    )



def factor_covariance_dates(*, end_date: date) -> list[date]:
    """Distinct factor_covariance trade_dates <= end_date (for in-memory as-of target selection)."""
    rows = fetch_all(
        "SELECT DISTINCT trade_date FROM factor_covariance WHERE trade_date <= :end_date ORDER BY trade_date",
        {"end_date": end_date},
    )
    return [row["trade_date"] for row in rows if isinstance(row.get("trade_date"), date)]


def factor_covariance_for_dates(*, dates: list[date]) -> list[dict[str, Any]]:
    """factor_covariance rows for an explicit set of (already as-of resolved) trade_dates.

    Each date's rows are ordered factor_i, factor_j — identical to factor_covariance_as_of's
    per-date result, so grouping by trade_date reproduces the single-date as-of read.
    """
    selected = sorted({d for d in dates if isinstance(d, date)})
    if not selected:
        return []
    return fetch_all(
        """
        SELECT trade_date, factor_i, factor_j, cov
        FROM factor_covariance
        WHERE trade_date = ANY(:dates)
        ORDER BY trade_date, factor_i, factor_j
        """,
        {"dates": selected},
    )
