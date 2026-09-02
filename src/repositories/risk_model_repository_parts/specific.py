"""risk_model_repository 拆分 · 特异（specific returns/risk upsert/读）（GOD-FILE-SPLIT-001 B1、纯移零逻辑改）。"""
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
    SPECIFIC_RETURNS_DOMAIN,
    SPECIFIC_RISK_DOMAIN,
    execute_generation_write,
)
from src.utils.coercion import to_float
from src.repositories.risk_model_repository_parts.helpers import *  # noqa: F401,F403


def upsert_specific_returns(trade_date: date, specific_return_rows: list[dict[str, Any]]) -> int:
    payload = [
        {
            "trade_date": trade_date.isoformat(),
            "ts_code": str(row["ts_code"]).upper(),
            "specific_return": float(row["specific_return"]),
            "predicted_return": to_float(row.get("predicted_return")),
            "excess_return": to_float(row.get("excess_return") if "excess_return" in row else row.get("return")),
            "industry_code": row.get("industry_code"),
        }
        for row in specific_return_rows
        if row.get("ts_code") and row.get("specific_return") is not None
    ]
    if not payload:
        return 0
    return execute_generation_write(
        sql="""
        WITH payload AS (
            SELECT *
            FROM jsonb_to_recordset(CAST(:items AS jsonb)) AS x(
                trade_date date,
                ts_code text,
                specific_return double precision,
                predicted_return double precision,
                excess_return double precision,
                industry_code text
            )
        )
        INSERT INTO specific_returns (
            trade_date, ts_code, specific_return, predicted_return,
            excess_return, industry_code, created_at, updated_at
        )
        SELECT
            trade_date, ts_code, specific_return, predicted_return,
            excess_return, industry_code, now(), now()
        FROM payload
        ON CONFLICT (trade_date, ts_code)
        DO UPDATE SET
            specific_return = EXCLUDED.specific_return,
            predicted_return = EXCLUDED.predicted_return,
            excess_return = EXCLUDED.excess_return,
            industry_code = EXCLUDED.industry_code,
            updated_at = now()
        RETURNING 1
        """,
        params={"items": json.dumps(payload, ensure_ascii=False, default=str)},
        domain=SPECIFIC_RETURNS_DOMAIN,
        data_as_of=trade_date,
        disable_timescale_dml_limit=True,
    )


def specific_returns_for_date(trade_date: date, *, ts_codes: list[str] | None = None) -> list[dict[str, Any]]:
    where = ["trade_date = :trade_date"]
    params: dict[str, Any] = {"trade_date": trade_date}
    if ts_codes:
        where.append("ts_code = ANY(:ts_codes)")
        params["ts_codes"] = [str(code).upper() for code in ts_codes if code]
    return fetch_all(
        f"""
        SELECT trade_date, ts_code, specific_return, predicted_return, excess_return, industry_code
        FROM specific_returns
        WHERE {" AND ".join(where)}
        ORDER BY ts_code
        """,
        params,
    )


def specific_returns_between(*, start_date: date, end_date: date, ts_codes: list[str] | None = None) -> list[dict[str, Any]]:
    where = ["trade_date BETWEEN :start_date AND :end_date"]
    params: dict[str, Any] = {"start_date": start_date, "end_date": end_date}
    if ts_codes:
        where.append("ts_code = ANY(:ts_codes)")
        params["ts_codes"] = [str(code).upper() for code in ts_codes if code]
    return fetch_all(
        f"""
        SELECT trade_date, ts_code, specific_return, predicted_return, excess_return, industry_code
        FROM specific_returns
        WHERE {" AND ".join(where)}
        ORDER BY trade_date, ts_code
        """,
        params,
    )


def specific_return_codes_between(*, start_date: date, end_date: date) -> list[str]:
    rows = fetch_all(
        """
        SELECT DISTINCT ts_code
        FROM specific_returns
        WHERE trade_date BETWEEN :start_date AND :end_date
        ORDER BY ts_code
        """,
        {"start_date": start_date, "end_date": end_date},
    )
    return [str(row["ts_code"]).upper() for row in rows if row.get("ts_code")]



def upsert_specific_risk(trade_date: date, specific_risk_result: dict[str, Any]) -> int:
    payload = [
        {
            "trade_date": trade_date.isoformat(),
            "ts_code": str(row["ts_code"]).upper(),
            "var": row.get("variance"),
        }
        for row in specific_risk_result.get("rows", [])
        if row.get("ts_code")
    ]
    if not payload:
        return 0
    return execute_generation_write(
        sql="""
        WITH payload AS (
            SELECT *
            FROM jsonb_to_recordset(CAST(:items AS jsonb)) AS x(
                trade_date date,
                ts_code text,
                var double precision
            )
        )
        INSERT INTO specific_risk (trade_date, ts_code, var, created_at, updated_at)
        SELECT trade_date, ts_code, var, now(), now()
        FROM payload
        ON CONFLICT (trade_date, ts_code)
        DO UPDATE SET var = EXCLUDED.var, updated_at = now()
        RETURNING 1
        """,
        params={"items": json.dumps(payload, ensure_ascii=False, default=str)},
        domain=SPECIFIC_RISK_DOMAIN,
        data_as_of=trade_date,
        disable_timescale_dml_limit=True,
    )



def specific_risk_as_of(as_of: date, *, ts_codes: list[str] | None = None, exact: bool = False) -> list[dict[str, Any]]:
    target = _latest_table_date("specific_risk", as_of, exact=exact)
    if target is None:
        return []
    where = ["trade_date = :target"]
    params: dict[str, Any] = {"target": target}
    if ts_codes:
        where.append("ts_code = ANY(:ts_codes)")
        params["ts_codes"] = [str(code).upper() for code in ts_codes]
    return fetch_all(
        f"""
        SELECT trade_date, ts_code, var
        FROM specific_risk
        WHERE {" AND ".join(where)}
        ORDER BY ts_code
        """,
        params,
    )



def specific_risk_dates(*, end_date: date) -> list[date]:
    """Distinct specific_risk trade_dates <= end_date (for in-memory as-of target selection)."""
    rows = fetch_all(
        "SELECT DISTINCT trade_date FROM specific_risk WHERE trade_date <= :end_date ORDER BY trade_date",
        {"end_date": end_date},
    )
    return [row["trade_date"] for row in rows if isinstance(row.get("trade_date"), date)]


def specific_risk_for_dates(*, dates: list[date], ts_codes: list[str] | None = None) -> list[dict[str, Any]]:
    """specific_risk rows for an explicit set of trade_dates, optionally filtered to ts_codes.

    Per date the rows are ordered by ts_code — identical to specific_risk_as_of's per-date
    result, so grouping by trade_date (+ ts_code filter) reproduces the single-date as-of read.
    """
    selected = sorted({d for d in dates if isinstance(d, date)})
    if not selected:
        return []
    where = ["trade_date = ANY(:dates)"]
    params: dict[str, Any] = {"dates": selected}
    if ts_codes:
        where.append("ts_code = ANY(:ts_codes)")
        params["ts_codes"] = [str(code).upper() for code in ts_codes]
    return fetch_all(
        f"""
        SELECT trade_date, ts_code, var
        FROM specific_risk
        WHERE {" AND ".join(where)}
        ORDER BY trade_date, ts_code
        """,
        params,
    )
