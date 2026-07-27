"""risk_model_repository 拆分 · 共享底层 helper（GOD-FILE-SPLIT-001 B1、纯移零逻辑改）。

叶子模块：私有 _rolling/_load/_finite/_bulk_upsert/_latest_table_date 等 + RM 常量。
__all__ 显式含私有名，供 parts 与 facade `import *` 取全（含 mock 靶）。
"""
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
from src.quant.fundamental_ttm import (
    FUNDAMENTAL_PERIOD_LIMIT,
    cmra_cumulative_path,
    rebuild_ttm_flows,
    strict_previous_year_period,
    ttm_yoy,
)
from src.repositories import pit_data_repository
from src.utils.coercion import to_float


DEFAULT_BENCHMARK_INDEXES = ("000300.SH", "000905.SH", "000906.SH", "000852.SH")
RISK_MODEL_HISTORY_LOOKBACK_DAYS = 800


def _load_return_histories(ts_codes: list[str], as_of: date, *, lookback_days: int) -> dict[str, dict[str, Any]]:
    # PA-5-7: thin indexed read off materialized daily_returns/market_returns (history-relative),
    # replacing the ~25s all-market panel + LAG WindowAgg. Output columns are byte-identical to the
    # old final SELECT (return/market_return/excess_return/turnover histories), with the SAME FILTERs;
    # INNER JOIN market_returns replicates the old series⋈market (drops dates with no market_ret);
    # excess = ret - market_ret derived in-read (not stored). 口径 = history-relative (architect blessed).
    ts_codes = sorted(set(ts_codes))  # dedupe for JOIN UNNEST (= ANY set-semantics; UNNEST multiplies dups)
    rows = fetch_all(
        """
        SELECT
            d.ts_code,
            ARRAY_AGG(d.ret ORDER BY d.trade_date) FILTER (WHERE d.ret IS NOT NULL) AS return_history,
            ARRAY_AGG(mk.market_ret ORDER BY d.trade_date) FILTER (WHERE d.ret IS NOT NULL AND mk.market_ret IS NOT NULL) AS market_return_history,
            ARRAY_AGG(d.ret - mk.market_ret ORDER BY d.trade_date) FILTER (WHERE d.ret IS NOT NULL AND mk.market_ret IS NOT NULL) AS excess_return_history,
            ARRAY_AGG(d.turnover_rate ORDER BY d.trade_date) FILTER (WHERE d.turnover_rate IS NOT NULL) AS turnover_history
        FROM daily_returns d
        JOIN market_returns mk ON mk.trade_date = d.trade_date
        JOIN unnest(CAST(:ts_codes AS text[])) AS u(code) ON u.code = d.ts_code
        WHERE d.trade_date > :as_of - (CAST(:lookback_days AS integer) * INTERVAL '1 day')
          AND d.trade_date <= :as_of
        GROUP BY d.ts_code
        """,
        {"as_of": as_of, "lookback_days": max(int(lookback_days), 1), "ts_codes": ts_codes},
    )
    return {
        str(row["ts_code"]).upper(): {
            "return_history": row.get("return_history") or [],
            "market_return_history": row.get("market_return_history") or [],
            "excess_return_history": row.get("excess_return_history") or [],
            "turnover_history": row.get("turnover_history") or [],
        }
        for row in rows
    }


def _load_financial_histories(ts_codes: list[str], as_of: date) -> dict[str, dict[str, Any]]:
    income_rows = fetch_all(
        """
        WITH vintage AS (
            SELECT DISTINCT ON (ts_code, end_date)
                ts_code,
                end_date,
                ann_date,
                total_revenue::double precision AS total_revenue,
                oper_cost::double precision AS oper_cost,
                sell_exp::double precision AS sell_exp,
                admin_exp::double precision AS admin_exp,
                operate_profit::double precision AS operate_profit,
                total_profit::double precision AS total_profit,
                n_income_attr_p::double precision AS n_income_attr_p
            FROM income_statements
            WHERE ts_code = ANY(:ts_codes)
              AND ann_date IS NOT NULL
              AND ann_date <= :as_of
            ORDER BY ts_code, end_date DESC, ann_date DESC, COALESCE(update_flag, '') DESC, COALESCE(report_type, '') DESC
        ),
        ranked AS (
            SELECT
                ts_code,
                end_date,
                ann_date,
                total_revenue, oper_cost, sell_exp, admin_exp,
                operate_profit, total_profit, n_income_attr_p,
                ROW_NUMBER() OVER (PARTITION BY ts_code ORDER BY end_date DESC, ann_date DESC) AS rn
            FROM vintage
        )
        SELECT ts_code, end_date, ann_date, total_revenue, oper_cost, sell_exp,
               admin_exp, operate_profit, total_profit, n_income_attr_p
        FROM ranked
        WHERE rn <= :limit
        ORDER BY ts_code, end_date DESC
        """,
        {"ts_codes": ts_codes, "as_of": as_of, "limit": FUNDAMENTAL_PERIOD_LIMIT},
    )
    cashflow_rows = fetch_all(
        """
        WITH vintage AS (
            SELECT DISTINCT ON (ts_code, end_date)
                ts_code,
                end_date,
                ann_date,
                n_cashflow_act::double precision AS n_cashflow_act,
                depr_fa_coga_dpba::double precision AS depr_fa_coga_dpba
            FROM cashflow_statements
            WHERE ts_code = ANY(:ts_codes)
              AND ann_date IS NOT NULL
              AND ann_date <= :as_of
            ORDER BY ts_code, end_date DESC, ann_date DESC, COALESCE(update_flag, '') DESC, COALESCE(report_type, '') DESC
        ),
        ranked AS (
            SELECT
                ts_code,
                end_date,
                ann_date,
                n_cashflow_act,
                depr_fa_coga_dpba,
                ROW_NUMBER() OVER (PARTITION BY ts_code ORDER BY end_date DESC, ann_date DESC) AS rn
            FROM vintage
        )
        SELECT ts_code, end_date, ann_date, n_cashflow_act, depr_fa_coga_dpba
        FROM ranked
        WHERE rn <= :limit
        ORDER BY ts_code, end_date DESC
        """,
        {"ts_codes": ts_codes, "as_of": as_of, "limit": FUNDAMENTAL_PERIOD_LIMIT},
    )
    indicator_rows = fetch_all(
        """
        WITH vintage AS (
            SELECT DISTINCT ON (ts_code, end_date)
                ts_code, end_date, ann_date, eps::double precision AS eps
            FROM financial_indicators
            WHERE ts_code = ANY(:ts_codes)
              AND ann_date IS NOT NULL
              AND ann_date <= :as_of
            ORDER BY ts_code, end_date DESC, ann_date DESC,
                     COALESCE(update_flag, '') DESC, COALESCE(report_type, '') DESC
        ),
        ranked AS (
            SELECT *, ROW_NUMBER() OVER (
                PARTITION BY ts_code ORDER BY end_date DESC, ann_date DESC
            ) AS rn
            FROM vintage
        )
        SELECT ts_code, end_date, ann_date, eps
        FROM ranked
        WHERE rn <= :limit
        ORDER BY ts_code, end_date DESC
        """,
        {"ts_codes": ts_codes, "as_of": as_of, "limit": FUNDAMENTAL_PERIOD_LIMIT},
    )
    balance_rows = fetch_all(
        """
        WITH vintage AS (
            SELECT DISTINCT ON (ts_code, end_date)
                ts_code, end_date, ann_date
            FROM balance_sheets
            WHERE ts_code = ANY(:ts_codes)
              AND ann_date IS NOT NULL
              AND ann_date <= :as_of
            ORDER BY ts_code, end_date DESC, ann_date DESC,
                     COALESCE(update_flag, '') DESC, COALESCE(report_type, '') DESC
        ),
        ranked AS (
            SELECT *, ROW_NUMBER() OVER (
                PARTITION BY ts_code ORDER BY end_date DESC, ann_date DESC
            ) AS rn
            FROM vintage
        )
        SELECT ts_code, end_date, ann_date
        FROM ranked
        WHERE rn <= :limit
        ORDER BY ts_code, end_date DESC
        """,
        {"ts_codes": ts_codes, "as_of": as_of, "limit": FUNDAMENTAL_PERIOD_LIMIT},
    )
    income_by_code = _financial_rows_by_code(income_rows)
    cashflow_by_code = _financial_rows_by_code(cashflow_rows)
    indicator_by_code = _financial_rows_by_code(indicator_rows)
    balance_by_code = _financial_rows_by_code(balance_rows)
    return {
        code: _canonical_ttm_descriptors(
            income_by_code.get(code, []),
            cashflow_by_code.get(code, []),
            indicator_by_code.get(code, []),
            balance_by_code.get(code, []),
        )
        for code in sorted(
            set(income_by_code) | set(cashflow_by_code) | set(indicator_by_code) | set(balance_by_code)
        )
    }


def _load_bulk_quote_rows(*, preload_start: date, end_date: date) -> list[dict[str, Any]]:
    return fetch_all(
        """
        SELECT
            q.ts_code,
            m.name,
            m.status,
            m.list_date,
            q.trade_date,
            q.close::double precision AS close,
            q.pre_close::double precision AS pre_close,
            q.pct_chg::double precision AS pct_chg,
            q.amount::double precision AS amount,
            af.adj_factor::double precision AS adj_factor,
            b.total_mv::double precision AS total_mv,
            b.circ_mv::double precision AS circ_mv,
            b.pb::double precision AS pb,
            b.pe_ttm::double precision AS pe_ttm,
            b.turnover_rate::double precision AS turnover_rate
        FROM ts_daily_quotes q
        LEFT JOIN stock_metadata m ON m.ts_code = q.ts_code
        LEFT JOIN ts_adj_factors af
          ON af.ts_code = q.ts_code AND af.trade_date = q.trade_date
        LEFT JOIN ts_daily_basic b
          ON b.ts_code = q.ts_code AND b.trade_date = q.trade_date
        WHERE q.trade_date > :preload_start
          AND q.trade_date <= :end_date
        ORDER BY q.ts_code, q.trade_date
        """,
        {"preload_start": preload_start, "end_date": end_date},
    )


def _load_bulk_financial_indicator_rows(ts_codes: list[str], *, end_date: date) -> list[dict[str, Any]]:
    if not ts_codes:
        return []
    return fetch_all(
        """
        WITH vintage AS (
        SELECT DISTINCT ON (ts_code, end_date)
            ts_code,
            end_date,
            ann_date,
            report_type,
            update_flag,
            roe::double precision AS roe,
            grossprofit_margin::double precision AS grossprofit_margin,
            netprofit_margin::double precision AS netprofit_margin,
            debt_to_assets::double precision AS debt_to_assets,
            eps::double precision AS eps,
            bps::double precision AS bps,
            ocfps::double precision AS ocfps
        FROM financial_indicators
        WHERE ts_code = ANY(:ts_codes)
          AND ann_date IS NOT NULL
          AND ann_date <= :end_date
        ORDER BY ts_code, end_date DESC, ann_date DESC, COALESCE(update_flag, '') DESC, COALESCE(report_type, '') DESC
        ), ranked AS (
            SELECT *, ROW_NUMBER() OVER (PARTITION BY ts_code ORDER BY end_date DESC, ann_date DESC) AS rn
            FROM vintage
        )
        SELECT * FROM ranked WHERE rn <= :limit ORDER BY ts_code, end_date DESC, ann_date DESC
        """,
        {"ts_codes": ts_codes, "end_date": end_date, "limit": FUNDAMENTAL_PERIOD_LIMIT},
    )


def _load_bulk_income_rows(ts_codes: list[str], *, end_date: date) -> list[dict[str, Any]]:
    if not ts_codes:
        return []
    return fetch_all(
        """
        WITH vintage AS (
        SELECT DISTINCT ON (ts_code, end_date)
            ts_code,
            end_date,
            ann_date,
            report_type,
            update_flag,
            total_revenue::double precision AS total_revenue,
            oper_cost::double precision AS oper_cost,
            sell_exp::double precision AS sell_exp,
            admin_exp::double precision AS admin_exp,
            operate_profit::double precision AS operate_profit,
            total_profit::double precision AS total_profit,
            n_income_attr_p::double precision AS n_income_attr_p
        FROM income_statements
        WHERE ts_code = ANY(:ts_codes)
          AND ann_date IS NOT NULL
          AND ann_date <= :end_date
        ORDER BY ts_code, end_date DESC, ann_date DESC, COALESCE(update_flag, '') DESC, COALESCE(report_type, '') DESC
        ), ranked AS (
            SELECT *, ROW_NUMBER() OVER (PARTITION BY ts_code ORDER BY end_date DESC, ann_date DESC) AS rn
            FROM vintage
        )
        SELECT * FROM ranked WHERE rn <= :limit ORDER BY ts_code, end_date DESC, ann_date DESC
        """,
        {"ts_codes": ts_codes, "end_date": end_date, "limit": FUNDAMENTAL_PERIOD_LIMIT},
    )


def _load_bulk_balance_rows(ts_codes: list[str], *, end_date: date) -> list[dict[str, Any]]:
    if not ts_codes:
        return []
    return fetch_all(
        """
        WITH vintage AS (
        SELECT DISTINCT ON (ts_code, end_date)
            ts_code,
            end_date,
            ann_date,
            report_type,
            update_flag,
            total_assets::double precision AS total_assets,
            total_liab::double precision AS total_liab,
            total_hldr_eqy_inc_min_int::double precision AS total_hldr_eqy_inc_min_int
        FROM balance_sheets
        WHERE ts_code = ANY(:ts_codes)
          AND ann_date IS NOT NULL
          AND ann_date <= :end_date
        ORDER BY ts_code, end_date DESC, ann_date DESC, COALESCE(update_flag, '') DESC, COALESCE(report_type, '') DESC
        ), ranked AS (
            SELECT *, ROW_NUMBER() OVER (PARTITION BY ts_code ORDER BY end_date DESC, ann_date DESC) AS rn
            FROM vintage
        )
        SELECT * FROM ranked WHERE rn <= :limit ORDER BY ts_code, end_date DESC, ann_date DESC
        """,
        {"ts_codes": ts_codes, "end_date": end_date, "limit": FUNDAMENTAL_PERIOD_LIMIT},
    )


def _load_bulk_cashflow_rows(ts_codes: list[str], *, end_date: date) -> list[dict[str, Any]]:
    if not ts_codes:
        return []
    return fetch_all(
        """
        WITH vintage AS (
        SELECT DISTINCT ON (ts_code, end_date)
            ts_code,
            end_date,
            ann_date,
            report_type,
            update_flag,
            n_cashflow_act::double precision AS n_cashflow_act,
            depr_fa_coga_dpba::double precision AS depr_fa_coga_dpba,
            free_cashflow::double precision AS free_cashflow
        FROM cashflow_statements
        WHERE ts_code = ANY(:ts_codes)
          AND ann_date IS NOT NULL
          AND ann_date <= :end_date
        ORDER BY ts_code, end_date DESC, ann_date DESC, COALESCE(update_flag, '') DESC, COALESCE(report_type, '') DESC
        ), ranked AS (
            SELECT *, ROW_NUMBER() OVER (PARTITION BY ts_code ORDER BY end_date DESC, ann_date DESC) AS rn
            FROM vintage
        )
        SELECT * FROM ranked WHERE rn <= :limit ORDER BY ts_code, end_date DESC, ann_date DESC
        """,
        {"ts_codes": ts_codes, "end_date": end_date, "limit": FUNDAMENTAL_PERIOD_LIMIT},
    )


def _financial_rows_by_code(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    result: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        code = str(row.get("ts_code") or "").upper()
        ann_date = pit_data_repository.date_value(row.get("ann_date"))
        end_date = pit_data_repository.date_value(row.get("end_date"))
        if not code or ann_date is None:
            continue
        normalized = {**row, "ts_code": code, "ann_date": ann_date, "end_date": end_date}
        normalized.pop("rn", None)
        normalized.pop("_rn", None)
        result.setdefault(code, []).append(normalized)
    for items in result.values():
        items.sort(
            key=lambda item: (
                item.get("end_date") or date.min,
                item.get("ann_date") or date.min,
                str(item.get("update_flag") or ""),
                str(item.get("report_type") or ""),
            ),
            reverse=True,
        )
    return result


def _latest_announced_row(rows: list[dict[str, Any]], as_of: date) -> dict[str, Any] | None:
    for row in rows:
        ann_date = pit_data_repository.date_value(row.get("ann_date"))
        if ann_date is not None and ann_date <= as_of:
            return row
    return None


def _latest_announced_rows(rows: list[dict[str, Any]], as_of: date, *, limit: int) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen_end_dates: set[date] = set()
    for row in rows:
        ann_date = pit_data_repository.date_value(row.get("ann_date"))
        if ann_date is None or ann_date > as_of:
            continue
        end_date = pit_data_repository.date_value(row.get("end_date"))
        if end_date is not None and end_date in seen_end_dates:
            continue
        if end_date is not None:
            seen_end_dates.add(end_date)
        result.append(row)
        if len(result) >= max(int(limit), 1):
            break
    return result


def _canonical_ttm_descriptors(
    income_rows: list[dict[str, Any]],
    cashflow_rows: list[dict[str, Any]],
    indicator_rows: list[dict[str, Any]] | None = None,
    balance_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return only strict, period-labelled TTM descriptors for risk inputs."""

    periods: dict[str, dict[str, Any]] = {}
    for rows in (income_rows, cashflow_rows, indicator_rows or [], balance_rows or []):
        for row in rows[:FUNDAMENTAL_PERIOD_LIMIT]:
            period = pit_data_repository.date_value(row.get("end_date"))
            if period is not None:
                periods.setdefault(period.isoformat(), {"end_date": period.isoformat()}).update(row)
    anchors = sorted(periods, reverse=True)[:FUNDAMENTAL_PERIOD_LIMIT]
    revenue_history: list[float] = []
    income_history: list[float] = []
    for anchor in reversed(anchors):
        detail = rebuild_ttm_flows(periods, anchor_period=anchor)
        revenue = _ttm_value(detail, "revenue")
        income = _ttm_value(detail, "n_income_attr_p")
        if revenue is not None:
            revenue_history.append(revenue)
        if income is not None:
            income_history.append(income)
    eps_history = [
        value
        for row in sorted(indicator_rows or [], key=lambda item: item.get("end_date") or date.min)
        for value in [to_float(row.get("eps"))]
        if value is not None
    ]
    if not anchors:
        return {
            "total_revenue_history": [],
            "n_income_attr_p_history": [],
            "eps_history": eps_history,
            "revenue_growth": None,
            "earnings_growth": None,
            "ttm_n_cashflow_act": None,
        }
    anchor = anchors[0]
    revenue_yoy = ttm_yoy(periods, anchor_period=anchor, field="revenue")
    income_yoy = ttm_yoy(periods, anchor_period=anchor, field="n_income_attr_p")
    current_ttm = rebuild_ttm_flows(periods, anchor_period=anchor)
    return {
        "fundamental_period_basis": "ttm_yoy",
        "fundamental_anchor_period": anchor,
        "fundamental_previous_period": strict_previous_year_period(anchor),
        # Keep the established keys, but their values are now canonical TTM.
        "total_revenue_history": revenue_history,
        "n_income_attr_p_history": income_history,
        "eps_history": eps_history,
        "revenue_growth": revenue_yoy.get("growth"),
        "earnings_growth": income_yoy.get("growth"),
        "ttm_n_cashflow_act": _ttm_value(current_ttm, "n_cashflow_act"),
        "fundamental_source_periods": {
            "revenue": revenue_yoy.get("source_periods"),
            "earnings": income_yoy.get("source_periods"),
            "cashflow": current_ttm.get("source_periods"),
        },
    }


def _ttm_value(detail: dict[str, Any], field: str) -> float | None:
    item = (detail.get("flows") or {}).get(field)
    if not isinstance(item, dict) or item.get("status") != "ok":
        return None
    return to_float(item.get("value"))


def _rolling_descriptors_from_histories(histories: dict[str, Any]) -> dict[str, float]:
    excess = np.asarray([float(value) for value in histories.get("excess_return_history") or []], dtype=float)
    market = np.asarray([float(value) for value in histories.get("market_return_history") or []], dtype=float)
    turnover = np.asarray([float(value) for value in histories.get("turnover_history") or []], dtype=float)
    values: dict[str, float] = {}
    beta_value = _rolling_beta(excess, market)
    if beta_value is not None:
        values["beta_252d_hl63"] = beta_value
    momentum_value = _rolling_momentum(excess)
    if momentum_value is not None:
        values["rstr_504d_lag21_hl126"] = momentum_value
    dastd_value = _rolling_dastd(excess)
    if dastd_value is not None:
        values["dastd_252d_hl42"] = dastd_value
    cmra_value = _rolling_cmra(excess)
    if cmra_value is not None:
        values["cmra_12m"] = cmra_value
    hsigma_value = _rolling_hsigma(excess, market, beta_value)
    if hsigma_value is not None:
        values["hsigma_252d_hl63"] = hsigma_value
    for window, name in (
        (risk_cfg.RISK_MODEL_CNE5_LIQUIDITY_STOM_DAYS, "stom_21d"),
        (risk_cfg.RISK_MODEL_CNE5_LIQUIDITY_STOQ_DAYS, "stoq_63d"),
        (risk_cfg.RISK_MODEL_CNE5_LIQUIDITY_STOA_DAYS, "stoa_252d"),
    ):
        liquidity_value = _rolling_turnover_log_sum(turnover, window)
        if liquidity_value is not None:
            values[name] = liquidity_value
    return values


def _finite_values(values: np.ndarray) -> np.ndarray:
    return values[np.isfinite(values)]


def _finite_aligned(left: np.ndarray, right: np.ndarray, *, window: int) -> tuple[np.ndarray, np.ndarray]:
    n = min(len(left), len(right), max(int(window), 1))
    if n <= 0:
        return np.array([], dtype=float), np.array([], dtype=float)
    a = left[-n:]
    b = right[-n:]
    mask = np.isfinite(a) & np.isfinite(b)
    return a[mask].astype(float), b[mask].astype(float)


def _rolling_beta(excess_values: np.ndarray, market_values: np.ndarray) -> float | None:
    excess, market = _finite_aligned(excess_values, market_values, window=risk_cfg.RISK_MODEL_CNE5_BETA_WINDOW_DAYS)
    if len(excess) < 20:
        return None
    weights = _ewma_weights(len(excess), risk_cfg.RISK_MODEL_CNE5_BETA_HALFLIFE_DAYS)
    market_mean = float(np.sum(market * weights) / np.sum(weights))
    excess_mean = float(np.sum(excess * weights) / np.sum(weights))
    covariance = float(np.sum(weights * (market - market_mean) * (excess - excess_mean)))
    variance = float(np.sum(weights * (market - market_mean) ** 2))
    return covariance / variance if variance > 0 else None


def _rolling_momentum(excess_values: np.ndarray) -> float | None:
    history = _finite_values(excess_values)
    lag = risk_cfg.RISK_MODEL_CNE5_MOMENTUM_LAG_DAYS
    window = risk_cfg.RISK_MODEL_CNE5_MOMENTUM_WINDOW_DAYS
    if len(history) <= lag + 20:
        return None
    series = history[-(window + lag) : -lag]
    weights = _ewma_weights(len(series), risk_cfg.RISK_MODEL_CNE5_MOMENTUM_HALFLIFE_DAYS)
    return float(np.sum(series * weights))


def _rolling_dastd(excess_values: np.ndarray) -> float | None:
    history = _finite_values(excess_values)[-risk_cfg.RISK_MODEL_CNE5_RESIDVOL_WINDOW_DAYS :]
    if len(history) < 20:
        return None
    weights = _ewma_weights(len(history), risk_cfg.RISK_MODEL_CNE5_RESIDVOL_HALFLIFE_DAYS)
    mean = float(np.sum(history * weights) / np.sum(weights))
    return float(np.sqrt(np.sum(weights * (history - mean) ** 2)))


def _rolling_cmra(excess_values: np.ndarray) -> float | None:
    return cmra_cumulative_path(
        _finite_values(excess_values),
        month_count=risk_cfg.RISK_MODEL_CNE5_CMRA_MONTHS,
        sessions_per_month=21,
        min_samples=42,
    )


def _rolling_hsigma(excess_values: np.ndarray, market_values: np.ndarray, beta: float | None) -> float | None:
    if beta is None:
        return None
    excess, market = _finite_aligned(excess_values, market_values, window=risk_cfg.RISK_MODEL_CNE5_BETA_WINDOW_DAYS)
    if len(excess) < 20:
        return None
    residual = excess - beta * market
    return float(np.std(residual, ddof=0))


def _rolling_turnover_log_sum(turnover_values: np.ndarray, window: int) -> float | None:
    history = _finite_values(turnover_values)
    if len(history) < max(1, min(int(window), 5)):
        single = history[-1] if len(history) else None
        return math.log1p(float(single)) if single is not None and single >= 0 else None
    total = sum(max(float(value), 0.0) for value in history[-int(window) :])
    return math.log1p(total)


def _ewma_weights(length: int, halflife: int) -> np.ndarray:
    if length <= 0:
        return np.array([], dtype=float)
    age = np.arange(length - 1, -1, -1, dtype=float)
    weights = np.power(0.5, age / max(float(halflife), 1.0))
    return weights / weights.sum()


def _bulk_upsert(sql: str, payload: list[dict[str, Any]]) -> int:
    if not payload:
        return 0
    with session_scope() as session:
        session.execute(text("SET LOCAL timescaledb.max_tuples_decompressed_per_dml_transaction = 0"))
        rows = session.execute(
            text(sql),
            {"items": json.dumps(payload, ensure_ascii=False, default=str)},
        ).fetchall()
        return len(rows)


def _latest_table_date(table: str, as_of: date, *, exact: bool) -> date | None:
    comparator = "=" if exact else "<="
    value = fetch_val(
        f"""
        SELECT MAX(trade_date)::date
        FROM {table}
        WHERE trade_date {comparator} :as_of
        """,
        {"as_of": as_of},
    )
    return pit_data_repository.date_value(value)


__all__ = [
    "_load_return_histories",
    "_load_financial_histories",
    "_load_bulk_quote_rows",
    "_load_bulk_financial_indicator_rows",
    "_load_bulk_income_rows",
    "_load_bulk_balance_rows",
    "_load_bulk_cashflow_rows",
    "_financial_rows_by_code",
    "_latest_announced_row",
    "_latest_announced_rows",
    "_canonical_ttm_descriptors",
    "_rolling_descriptors_from_histories",
    "_finite_values",
    "_finite_aligned",
    "_rolling_beta",
    "_rolling_momentum",
    "_rolling_dastd",
    "_rolling_cmra",
    "_rolling_hsigma",
    "_rolling_turnover_log_sum",
    "_ewma_weights",
    "_bulk_upsert",
    "_latest_table_date",
    "DEFAULT_BENCHMARK_INDEXES",
    "RISK_MODEL_HISTORY_LOOKBACK_DAYS",
]
