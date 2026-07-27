"""risk_model_repository 拆分 · 因子收益（returns upsert/读 + fast_return_panel）（GOD-FILE-SPLIT-001 B1、纯移零逻辑改）。"""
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
from src.utils.coercion import to_float
from src.repositories.risk_model_repository_parts.helpers import *  # noqa: F401,F403
from src.repositories.risk_model_repository_parts.estimation_panel import previous_trade_date  # noqa: F401
from src.repositories.risk_model_repository_parts.factor_return_latest import (
    load_factor_returns_as_of as _load_factor_returns_as_of,
)
from src.services.account.attribution_input_version_service import (
    FACTOR_RETURNS_DOMAIN,
    execute_generation_write,
)


ATTRIBUTION_MARKET_RETURNS_QUERY_VERSION = "attribution_market_returns_v1"


class AttributionMarketReturnsUnavailable(RuntimeError):
    """The exact continuous-session market primitive is absent or stale."""


def upsert_factor_returns(trade_date: date, factor_return_result: dict[str, Any]) -> int:
    all_returns = factor_return_result.get("factor_returns", {}).get("all") or {}
    payload = [
        {"trade_date": trade_date.isoformat(), "factor": str(factor), "ret": float(value)}
        for factor, value in all_returns.items()
        if value is not None
    ]
    if not payload:
        return 0
    return execute_generation_write(
        sql="""
        WITH payload AS (
            SELECT *
            FROM jsonb_to_recordset(CAST(:items AS jsonb)) AS x(
                trade_date date,
                factor text,
                ret double precision
            )
        )
        INSERT INTO factor_returns (trade_date, factor, ret, created_at, updated_at)
        SELECT trade_date, factor, ret, now(), now()
        FROM payload
        ON CONFLICT (trade_date, factor)
        DO UPDATE SET ret = EXCLUDED.ret, updated_at = now()
        RETURNING 1
        """,
        params={"items": json.dumps(payload, ensure_ascii=False, default=str)},
        domain=FACTOR_RETURNS_DOMAIN,
        data_as_of=trade_date,
        disable_timescale_dml_limit=True,
    )



def factor_returns_as_of(as_of: date, *, exact: bool = False) -> list[dict[str, Any]]:
    return _load_factor_returns_as_of(as_of, exact=exact, fetch_rows=fetch_all)


def factor_returns_history(as_of: date, *, lookback_days: int = 252) -> list[dict[str, Any]]:
    return fetch_all(
        """
        SELECT trade_date, factor, ret
        FROM factor_returns
        WHERE trade_date <= :as_of
          AND trade_date > :as_of - (CAST(:lookback_days AS integer) * INTERVAL '1 day')
        ORDER BY trade_date, factor
        """,
        {"as_of": as_of, "lookback_days": max(int(lookback_days), 1)},
    )


def factor_returns_between(*, start_date: date, end_date: date) -> list[dict[str, Any]]:
    return fetch_all(
        """
        SELECT trade_date, factor, ret
        FROM factor_returns
        WHERE trade_date BETWEEN :start_date AND :end_date
        ORDER BY trade_date, factor
        """,
        {"start_date": start_date, "end_date": end_date},
    )


def factor_return_dates(as_of: date, *, lookback_days: int = 252) -> list[date]:
    rows = fetch_all(
        """
        SELECT DISTINCT trade_date
        FROM factor_returns
        WHERE trade_date <= :as_of
          AND trade_date > :as_of - (CAST(:lookback_days AS integer) * INTERVAL '1 day')
        ORDER BY trade_date
        """,
        {"as_of": as_of, "lookback_days": max(int(lookback_days), 1)},
    )
    return [row["trade_date"] for row in rows if isinstance(row.get("trade_date"), date)]



def load_fast_return_panel(as_of: date) -> dict[str, Any]:
    prev_date = previous_trade_date(as_of)
    if prev_date is None:
        return {"as_of": as_of.isoformat(), "rows": [], "total_count": 0}
    current_quotes = fetch_all(
        """
        SELECT
            q.ts_code,
            q.close::double precision AS close
        FROM ts_daily_quotes q
        WHERE q.trade_date = :as_of
          AND q.close > 0
        ORDER BY q.ts_code
        """,
        {"as_of": as_of},
    )
    current_adj_rows = fetch_all(
        """
        SELECT
            ts_code,
            adj_factor::double precision AS adj_factor
        FROM ts_adj_factors
        WHERE trade_date = :as_of
          AND adj_factor > 0
        """,
        {"as_of": as_of},
    )
    current_basic_rows = fetch_all(
        """
        SELECT
            ts_code,
            total_mv::double precision AS total_mv
        FROM ts_daily_basic b
        WHERE trade_date = :as_of
        """,
        {"as_of": as_of},
    )
    prev_quotes = fetch_all(
        """
        SELECT
            q.ts_code,
            q.close::double precision AS close
        FROM ts_daily_quotes q
        WHERE q.trade_date = :prev_date
          AND q.close > 0
        """,
        {"prev_date": prev_date},
    )
    prev_adj_rows = fetch_all(
        """
        SELECT
            ts_code,
            adj_factor::double precision AS adj_factor
        FROM ts_adj_factors
        WHERE trade_date = :prev_date
          AND adj_factor > 0
        """,
        {"prev_date": prev_date},
    )
    return _fast_return_panel_from_raw_rows(
        as_of=as_of,
        current_quotes=current_quotes,
        current_adj_rows=current_adj_rows,
        current_basic_rows=current_basic_rows,
        prev_quotes=prev_quotes,
        prev_adj_rows=prev_adj_rows,
    )


def _fast_return_panel_from_raw_rows(
    *,
    as_of: date,
    current_quotes: list[dict[str, Any]],
    current_adj_rows: list[dict[str, Any]],
    current_basic_rows: list[dict[str, Any]],
    prev_quotes: list[dict[str, Any]],
    prev_adj_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Apply the canonical per-day attribution return calculation.

    ``current_quotes`` is sorted here to preserve the legacy SQL's ``ORDER BY
    q.ts_code`` accumulation order even when a batch query returns multiple dates.
    That order is part of the exact floating-point contract for ``market_ret``.
    """

    current_quotes = sorted(current_quotes, key=lambda row: str(row.get("ts_code") or ""))
    current_adj_by_code = {
        str(row["ts_code"]).upper(): row.get("adj_factor")
        for row in current_adj_rows
        if row.get("ts_code")
    }
    current_basic_by_code = {
        str(row["ts_code"]).upper(): row.get("total_mv")
        for row in current_basic_rows
        if row.get("ts_code")
    }
    prev_adj_by_code = {
        str(row["ts_code"]).upper(): row.get("adj_factor")
        for row in prev_adj_rows
        if row.get("ts_code")
    }
    prev_by_code = {
        str(row["ts_code"]).upper(): float(row["close"]) * float(prev_adj_by_code[str(row["ts_code"]).upper()])
        for row in prev_quotes
        if row.get("ts_code")
        and prev_adj_by_code.get(str(row["ts_code"]).upper()) is not None
    }
    current_returns: list[dict[str, Any]] = []
    market_numerator = 0.0
    market_denominator = 0.0
    for row in current_quotes:
        code = str(row.get("ts_code") or "").upper()
        if not code:
            continue
        adj_factor = current_adj_by_code.get(code)
        if adj_factor is None:
            continue
        prev_adj_close = prev_by_code.get(code)
        adj_close = float(row["close"]) * float(adj_factor)
        if prev_adj_close is None or adj_close is None or float(prev_adj_close) <= 0:
            continue
        ret = math.log(float(adj_close) / float(prev_adj_close))
        total_mv = current_basic_by_code.get(code)
        if total_mv is not None and float(total_mv) > 0:
            market_numerator += ret * float(total_mv)
            market_denominator += float(total_mv)
        current_returns.append({"ts_code": code, "ret": ret})
    market_ret = market_numerator / market_denominator if market_denominator > 0 else None
    panel_rows = [
        {
            "ts_code": row["ts_code"],
            "ret": row.get("ret"),
            "market_ret": market_ret,
            "excess_ret": (None if market_ret is None or row.get("ret") is None else float(row["ret"]) - market_ret),
        }
        for row in current_returns
    ]
    return {"as_of": as_of.isoformat(), "rows": panel_rows, "total_count": len(panel_rows)}


def load_attribution_return_panels_between(
    *,
    previous_by_date: dict[date, date],
    ts_codes: list[str] | None = None,
) -> dict[date, dict[str, Any]]:
    """Load attribution panels from the materialized return fact in one SQL.

    ``daily_returns`` is history-relative, so the query requires a row for the same
    code on the requested previous *market* date.  That restores the attribution
    oracle's continuous-session rule and excludes cross-suspension returns.  The
    all-market cap-weighted primitive is read from ``attribution_market_returns``;
    request handling never falls back to an all-market aggregation.
    """

    normalized_previous = {
        current: previous
        for current, previous in previous_by_date.items()
        if isinstance(current, date) and isinstance(previous, date)
    }
    if not normalized_previous:
        return {}
    normalized_codes = sorted({str(code).upper() for code in ts_codes or [] if code})
    if not normalized_codes:
        return {
            current: {"as_of": current.isoformat(), "rows": [], "total_count": 0}
            for current in sorted(normalized_previous)
        }
    date_pairs = [
        {"panel_date": current.isoformat(), "prior_trade_date": previous.isoformat()}
        for current, previous in sorted(normalized_previous.items())
    ]
    rows = fetch_all(
        """
        WITH requested AS MATERIALIZED (
            SELECT panel_date, prior_trade_date
            FROM jsonb_to_recordset(CAST(:date_pairs AS jsonb)) AS pair(
                panel_date date,
                prior_trade_date date
            )
        ),
        requested_codes AS MATERIALIZED (
            SELECT DISTINCT ts_code
            FROM unnest(CAST(:ts_codes AS text[])) AS requested_code(ts_code)
        ),
        asset_rows AS MATERIALIZED (
            SELECT
                pair.panel_date AS trade_date,
                current_row.ts_code,
                current_row.ret::double precision AS ret
            FROM requested pair
            CROSS JOIN requested_codes requested_code
            JOIN daily_returns current_row
              ON current_row.ts_code = requested_code.ts_code
             AND current_row.trade_date = pair.panel_date
            JOIN daily_returns previous_row
              ON previous_row.ts_code = current_row.ts_code
             AND previous_row.trade_date = pair.prior_trade_date
            WHERE current_row.ret IS NOT NULL
        ),
        market_context AS MATERIALIZED (
            SELECT
                pair.panel_date AS trade_date,
                pair.prior_trade_date AS requested_prior_trade_date,
                materialized.prior_trade_date,
                materialized.market_ret::double precision AS market_ret,
                materialized.sample_count,
                materialized.query_version,
                materialized.updated_at
            FROM requested pair
            LEFT JOIN attribution_market_returns materialized
              ON materialized.trade_date = pair.panel_date
        )
        SELECT
            market_context.trade_date,
            market_context.requested_prior_trade_date,
            market_context.prior_trade_date,
            market_context.market_ret,
            market_context.sample_count,
            market_context.query_version,
            market_context.updated_at,
            asset_rows.ts_code,
            asset_rows.ret
        FROM market_context
        LEFT JOIN asset_rows USING (trade_date)
        ORDER BY market_context.trade_date, asset_rows.ts_code
        """,
        {
            "date_pairs": json.dumps(date_pairs, separators=(",", ":")),
            "ts_codes": normalized_codes or None,
        },
    )
    grouped: dict[date, list[dict[str, Any]]] = {}
    market_by_date: dict[date, dict[str, Any]] = {}
    for row in rows:
        trade_date = row.get("trade_date")
        if not isinstance(trade_date, date):
            continue
        market_by_date.setdefault(trade_date, row)
        if not row.get("ts_code"):
            continue
        market_ret = row.get("market_ret")
        ret = row.get("ret")
        grouped.setdefault(trade_date, []).append(
            {
                "ts_code": str(row["ts_code"]).upper(),
                "ret": ret,
                "market_ret": market_ret,
                "excess_ret": (
                    None
                    if ret is None or market_ret is None
                    else float(ret) - float(market_ret)
                ),
            }
        )
    for current, expected_prior in normalized_previous.items():
        market = market_by_date.get(current)
        if (
            market is None
            or market.get("prior_trade_date") != expected_prior
            or market.get("requested_prior_trade_date") != expected_prior
            or market.get("market_ret") is None
            or not market.get("updated_at")
            or int(market.get("sample_count") or 0) <= 0
            or market.get("query_version") != ATTRIBUTION_MARKET_RETURNS_QUERY_VERSION
        ):
            raise AttributionMarketReturnsUnavailable(
                f"attribution market returns unavailable for {current.isoformat()}"
            )

    return {
        current: {
            "as_of": current.isoformat(),
            "rows": grouped.get(current, []),
            "total_count": int(market_by_date[current]["sample_count"]),
        }
        for current in sorted(normalized_previous)
    }


def load_fast_return_panels_between(*, start_date: date, end_date: date) -> dict[date, dict[str, Any]]:
    # perf F5 修①(口径裁 A·2026-07-10·market_ret 回炉 2026-07-10):改读 daily_returns 物化,
    # 替换原四组超表 join 全史扫(chunk exclusion 失效·233s)。
    # 口径:daily_returns=history-relative(LAG 按该股自身上一交易日·跨停牌);本 loader 供 F5 日度
    # 回归消费,读取层加**连续交易日过滤**(该股上一自身交易日 == 上一市场交易日·恰剔停牌跨日
    # Case-B 行)= 严格等价旧 panel;两口径并存是设计·消费方按用途选,★不动 daily_returns 本体。
    # 窗口边界:多取窗口前一市场交易日的物化行喂 LAG(首窗日的 prev 在窗外·防边界漏行/误剔)。
    # market_ret 回炉(diff gate 抓:10/242 天超 1e-4):不读 market_returns 物化(其按 history-
    # relative 全体行含 Case-B 聚合)——改在**连续过滤后的行集**上按旧公式原样聚合
    # (SUM(ret*total_mv)/SUM(total_mv)·权重=total_mv·剔 NULL/<=0),与个股 ret 同一行集。
    rows = fetch_all(
        """
        WITH open_days AS (
            SELECT cal_date::date AS trade_date,
                   LAG(cal_date::date) OVER (ORDER BY cal_date) AS prev_trade_date
            FROM trade_calendar
            WHERE exchange = 'SSE'
              AND CAST(is_open AS text) IN ('1', 't', 'true')
              AND cal_date <= :end_date
        ),
        bounds AS (
            -- 窗口装载下界 = 窗内首个市场交易日的前一市场交易日(无则退回 start_date)
            SELECT COALESCE(MIN(prev_trade_date), CAST(:start_date AS date)) AS load_start
            FROM open_days
            WHERE trade_date >= :start_date
              AND trade_date = (SELECT MIN(trade_date) FROM open_days WHERE trade_date >= :start_date)
        ),
        r AS (
            SELECT
                d.ts_code,
                d.trade_date,
                d.ret,
                d.total_mv,
                LAG(d.trade_date) OVER (PARTITION BY d.ts_code ORDER BY d.trade_date) AS prev_own_date
            FROM daily_returns d
            WHERE d.trade_date >= (SELECT load_start FROM bounds)
              AND d.trade_date <= :end_date
        ),
        filtered AS (
            SELECT r.ts_code, r.trade_date, r.ret, r.total_mv
            FROM r
            JOIN open_days od ON od.trade_date = r.trade_date
            WHERE r.trade_date BETWEEN :start_date AND :end_date
              AND r.ret IS NOT NULL
              AND r.prev_own_date = od.prev_trade_date
        ),
        market AS (
            SELECT trade_date, SUM(ret * total_mv) / NULLIF(SUM(total_mv), 0) AS market_ret
            FROM filtered
            WHERE total_mv IS NOT NULL
              AND total_mv > 0
            GROUP BY trade_date
        )
        SELECT
            f.trade_date,
            f.ts_code,
            f.ret,
            m.market_ret,
            f.ret - m.market_ret AS excess_ret
        FROM filtered f
        JOIN market m ON m.trade_date = f.trade_date
        ORDER BY f.trade_date, f.ts_code
        """,
        {"start_date": start_date, "end_date": end_date},
    )
    grouped: dict[date, list[dict[str, Any]]] = {}
    for row in rows:
        trade_date = row.get("trade_date")
        if not isinstance(trade_date, date) or not row.get("ts_code"):
            continue
        grouped.setdefault(trade_date, []).append(
            {
                "ts_code": str(row["ts_code"]).upper(),
                "ret": row.get("ret"),
                "market_ret": row.get("market_ret"),
                "excess_ret": row.get("excess_ret"),
            }
        )
    return {
        trade_date: {"as_of": trade_date.isoformat(), "rows": panel_rows, "total_count": len(panel_rows)}
        for trade_date, panel_rows in grouped.items()
    }
