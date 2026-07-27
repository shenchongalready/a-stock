"""risk_model_repository 拆分 · 因子暴露（exposures upsert/读 + exposure_panel_context tie-break）（GOD-FILE-SPLIT-001 B1、纯移零逻辑改）。"""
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
    FACTOR_EXPOSURES_DOMAIN,
    execute_generation_write,
)
from src.utils.coercion import to_float
from src.repositories.risk_model_repository_parts.helpers import *  # noqa: F401,F403


def upsert_factor_exposures(trade_date: date, exposure_panel: dict[str, Any]) -> int:
    payload: list[dict[str, Any]] = []
    for row in exposure_panel.get("rows", []):
        code = str(row.get("ts_code") or "").upper()
        if not code:
            continue
        exposures = row.get("exposures") if isinstance(row.get("exposures"), dict) else {}
        for factor, value in exposures.items():
            if value is None:
                continue
            payload.append({"trade_date": trade_date.isoformat(), "ts_code": code, "factor": str(factor), "value": float(value)})
    if not payload:
        return 0
    return execute_generation_write(
        sql="""
        WITH payload AS (
            SELECT *
            FROM jsonb_to_recordset(CAST(:items AS jsonb)) AS x(
                trade_date date,
                ts_code text,
                factor text,
                value double precision
            )
        )
        INSERT INTO factor_exposures (trade_date, ts_code, factor, value, created_at, updated_at)
        SELECT trade_date, ts_code, factor, value, now(), now()
        FROM payload
        ON CONFLICT (trade_date, ts_code, factor)
        DO UPDATE SET value = EXCLUDED.value, updated_at = now()
        RETURNING 1
        """,
        params={"items": json.dumps(payload, ensure_ascii=False, default=str)},
        domain=FACTOR_EXPOSURES_DOMAIN,
        data_as_of=trade_date,
        disable_timescale_dml_limit=True,
    )



def factor_exposures_as_of(as_of: date, *, ts_codes: list[str] | None = None, exact: bool = False) -> list[dict[str, Any]]:
    target = _latest_table_date("factor_exposures", as_of, exact=exact)
    if target is None:
        return []
    where = ["trade_date = :target"]
    params: dict[str, Any] = {"target": target}
    if ts_codes:
        where.append("ts_code = ANY(:ts_codes)")
        params["ts_codes"] = [str(code).upper() for code in ts_codes]
    return fetch_all(
        f"""
        SELECT trade_date, ts_code, factor, value
        FROM factor_exposures
        WHERE {" AND ".join(where)}
        ORDER BY ts_code, factor
        """,
        params,
    )


def factor_exposures_between(
    *,
    start_date: date,
    end_date: date,
    factors: list[str] | tuple[str, ...] | None = None,
    ts_codes: list[str] | tuple[str, ...] | None = None,
) -> list[dict[str, Any]]:
    where = ["trade_date BETWEEN :start_date AND :end_date"]
    params: dict[str, Any] = {"start_date": start_date, "end_date": end_date}
    if factors:
        where.append("factor = ANY(:factors)")
        params["factors"] = [str(factor) for factor in factors if factor]
    if ts_codes:
        where.append("ts_code = ANY(:ts_codes)")
        params["ts_codes"] = [str(code).upper() for code in ts_codes if code]
    return fetch_all(
        f"""
        SELECT trade_date, ts_code, factor, value
        FROM factor_exposures
        WHERE {" AND ".join(where)}
        ORDER BY trade_date, ts_code, factor
        """,
        params,
    )


def factor_exposures_for_dates(
    *,
    dates: list[date],
    ts_codes: list[str],
    factors: list[str] | None = None,
) -> list[dict[str, Any]]:
    selected_dates = sorted({item for item in dates if isinstance(item, date)})
    selected_codes = sorted({str(code).upper() for code in ts_codes if code})
    if not selected_dates or not selected_codes:
        return []
    params: dict[str, Any] = {"dates": selected_dates, "ts_codes": selected_codes}
    where = ["trade_date = ANY(:dates)", "ts_code = ANY(:ts_codes)"]
    if factors:
        params["factors"] = [str(factor) for factor in factors if factor]
        where.append("factor = ANY(:factors)")
    return fetch_all(
        f"""
        SELECT trade_date, ts_code, factor, value
        FROM factor_exposures
        WHERE {" AND ".join(where)}
        ORDER BY trade_date, ts_code, factor
        """,
        params,
    )


def factor_exposure_style_counts(dates: list[date]) -> dict[date, dict[str, int]]:
    if not dates:
        return {}
    rows = fetch_all(
        """
        SELECT trade_date, factor, COUNT(*)::integer AS count
        FROM factor_exposures
        WHERE trade_date = ANY(:dates)
        GROUP BY trade_date, factor
        """,
        {"dates": dates},
    )
    out: dict[date, dict[str, int]] = {}
    for row in rows:
        trade_date = row.get("trade_date")
        factor = str(row.get("factor") or "")
        if not isinstance(trade_date, date) or not factor:
            continue
        out.setdefault(trade_date, {})[factor] = int(row.get("count") or 0)
    return out


def factor_exposure_dates(*, start_date: date, end_date: date) -> list[date]:
    rows = fetch_all(
        """
        SELECT trade_date, COUNT(DISTINCT factor) AS factor_count
        FROM factor_exposures
        WHERE trade_date BETWEEN :start_date AND :end_date
        GROUP BY trade_date
        ORDER BY trade_date
        """,
        {"start_date": start_date, "end_date": end_date},
    )
    return [row["trade_date"] for row in rows if isinstance(row.get("trade_date"), date)]



def load_exposure_panel_context(as_of: date, *, ts_codes: list[str] | None = None) -> dict[str, dict[str, Any]]:
    if ts_codes and len(ts_codes) >= 1000:
        selected = {str(code).upper() for code in ts_codes if code}
        rows = [
            row
            for row in load_exposure_panel_context_between(start_date=as_of, end_date=as_of)
            if str(row.get("ts_code") or "").upper() in selected
        ]
        return {
            str(row["ts_code"]).upper(): {
                "mcap": row.get("mcap"),
                "industry_code": row.get("industry_code"),
                "industry_name": row.get("industry_name"),
            }
            for row in rows
            if row.get("ts_code")
        }
    where = ["b.trade_date = :as_of"]
    params: dict[str, Any] = {"as_of": as_of}
    if ts_codes:
        where.append("b.ts_code = ANY(:ts_codes)")
        params["ts_codes"] = [str(code).upper() for code in ts_codes]
    rows = fetch_all(
        f"""
        SELECT
            b.ts_code,
            b.total_mv::double precision AS mcap,
            im.industry_code,
            im.industry_name
        FROM ts_daily_basic b
        LEFT JOIN LATERAL (
            SELECT industry_code, industry_name
            FROM industry_membership im
            WHERE im.ts_code = b.ts_code
              AND im.level = 1
              AND im.in_date <= :as_of
              AND (im.out_date IS NULL OR im.out_date > :as_of)
            ORDER BY im.in_date DESC, im.industry_code, im.source
            LIMIT 1
        ) im ON TRUE
        WHERE {" AND ".join(where)}
        """,
        params,
    )
    return {
        str(row["ts_code"]).upper(): {
            "mcap": row.get("mcap"),
            "industry_code": row.get("industry_code"),
            "industry_name": row.get("industry_name"),
        }
        for row in rows
        if row.get("ts_code")
    }


def load_exposure_panel_context_between(
    *,
    start_date: date,
    end_date: date,
    ts_codes: list[str] | None = None,
) -> list[dict[str, Any]]:
    # perf F5 修③:原 per-row LATERAL(宽窗 132 万次探测·Memoize hits=0)改批量 LEFT JOIN +
    # ROW_NUMBER 去重——tie-break 三键(in_date DESC, industry_code, source)与 LATERAL LIMIT 1
    # 逐位同;无行业行时 LEFT JOIN 出单空行 rn=1 保留(与 LATERAL ON TRUE 同);as-of 区间谓词不变
    normalized_codes = (
        sorted({str(code).upper() for code in ts_codes if code})
        if ts_codes is not None
        else None
    )
    if ts_codes is not None and not normalized_codes:
        return []
    code_filter = (
        "AND b.ts_code = ANY(CAST(:ts_codes AS text[]))"
        if normalized_codes is not None
        else ""
    )
    return fetch_all(
        f"""
        WITH ctx AS (
            SELECT
                b.trade_date,
                b.ts_code,
                b.total_mv::double precision AS mcap,
                im.industry_code,
                im.industry_name,
                ROW_NUMBER() OVER (
                    PARTITION BY b.trade_date, b.ts_code
                    ORDER BY im.in_date DESC, im.industry_code, im.source
                ) AS rn
            FROM ts_daily_basic b
            LEFT JOIN industry_membership im
              ON im.ts_code = b.ts_code
             AND im.level = 1
             AND im.in_date <= b.trade_date
             AND (im.out_date IS NULL OR im.out_date > b.trade_date)
            WHERE b.trade_date BETWEEN :start_date AND :end_date
              {code_filter}
        )
        SELECT trade_date, ts_code, mcap, industry_code, industry_name
        FROM ctx
        WHERE rn = 1
        ORDER BY trade_date, ts_code
        """,
        {
            "start_date": start_date,
            "end_date": end_date,
            **({"ts_codes": normalized_codes} if normalized_codes is not None else {}),
        },
    )
