"""Raw execution + qfq signal market loader for the quant backtest."""
from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any

import pandas as pd

from src.infrastructure.postgres import fetch_all
from src.utils.coercion import to_float


logger = logging.getLogger(__name__)


def load_quant_backtest_rows(
    *,
    ts_codes: list[str],
    start_date: date,
    end_date: date,
    lookback_days: int,
    max_symbols: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lookback_start = start_date - timedelta(days=max(1, int(lookback_days)))
    normalized = _normalize_codes(ts_codes)
    if not normalized:
        raise ValueError("ts_codes is required")
    limited = normalized[: max(1, min(int(max_symbols or len(normalized)), 200))]
    rows = fetch_all(
        """
        WITH joined AS (
            SELECT
                q.ts_code,
                q.trade_date,
                q.open::double precision AS open,
                q.high::double precision AS high,
                q.low::double precision AS low,
                q.close::double precision AS close,
                q.pre_close::double precision AS pre_close,
                q.pct_chg::double precision AS pct_chg,
                q.vol::double precision AS volume,
                q.amount::double precision AS amount,
                l.up_limit::double precision AS up_limit,
                l.down_limit::double precision AS down_limit,
                m.name AS name,
                af.adj_factor::double precision AS adj_factor
            FROM ts_daily_quotes q
            LEFT JOIN (
                SELECT ts_code, trade_date, adj_factor
                FROM ts_adj_factors
                WHERE trade_date BETWEEN :lookback_start AND :end_date
            ) af
              ON af.ts_code = q.ts_code AND af.trade_date = q.trade_date
            LEFT JOIN (
                SELECT ts_code, trade_date, up_limit, down_limit
                FROM ts_daily_limits
                WHERE trade_date BETWEEN :lookback_start AND :end_date
            ) l
              ON l.ts_code = q.ts_code AND l.trade_date = q.trade_date
            LEFT JOIN stock_metadata m
              ON m.ts_code = q.ts_code
            WHERE q.ts_code = ANY(:ts_codes)
              AND q.trade_date BETWEEN :lookback_start AND :end_date
              AND q.close IS NOT NULL
        ),
        anchored AS (
            SELECT
                joined.*,
                FIRST_VALUE(adj_factor) OVER (
                    PARTITION BY ts_code ORDER BY trade_date DESC
                ) AS anchor_adj_factor
            FROM joined
        )
        SELECT
            anchored.*,
            close * adj_factor / NULLIF(anchor_adj_factor, 0) AS close_adj
        FROM anchored
        ORDER BY trade_date, ts_code
        """,
        {"ts_codes": limited, "lookback_start": lookback_start, "end_date": end_date},
    )
    return _exclude_incomplete_symbols(rows)


def field_panel(rows: list[dict[str, Any]], field: str) -> pd.DataFrame:
    frame = pd.DataFrame(list(rows))
    if frame.empty or field not in frame.columns:
        return pd.DataFrame()
    values = frame[["trade_date", "ts_code", field]].copy()
    values["trade_date"] = pd.to_datetime(values["trade_date"]).dt.date
    values["ts_code"] = values["ts_code"].astype(str).str.upper()
    values[field] = pd.to_numeric(values[field], errors="coerce")
    return values.pivot_table(index="trade_date", columns="ts_code", values=field, aggfunc="last").sort_index()


def _exclude_incomplete_symbols(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    all_codes = {str(row.get("ts_code") or "").upper() for row in rows if row.get("ts_code")}
    missing_rows = sum(1 for row in rows if to_float(row.get("adj_factor")) in (None, 0))
    invalid_codes = {
        str(row.get("ts_code") or "").upper()
        for row in rows
        if to_float(row.get("adj_factor")) in (None, 0)
        or to_float(row.get("anchor_adj_factor")) in (None, 0)
    }
    eligible = [
        {key: value for key, value in row.items() if key not in {"adj_factor", "anchor_adj_factor"}}
        for row in rows
        if str(row.get("ts_code") or "").upper() not in invalid_codes
    ]
    dropped_rows = len(rows) - len(eligible)
    reasons: list[dict[str, Any]] = []
    if invalid_codes:
        sample = sorted(invalid_codes)[:20]
        reason = (
            f"{len(invalid_codes)} 只股票存在缺失 adj_factor，已整票剔除；"
            f"缺因子行 {missing_rows}，剔除行情行 {dropped_rows}"
        )
        reasons.append(
            {
                "stage": "adj_factor_coverage",
                "reason": reason,
                "dropped_symbols": len(invalid_codes),
                "missing_rows": missing_rows,
                "dropped_rows": dropped_rows,
                "sample_ts_codes": sample,
            }
        )
        logger.warning("quant backtest qfq degraded: %s sample=%s", reason, sample)
    meta = {
        "signal_price_basis": "qfq",
        "execution_price_basis": "raw",
        "degraded": bool(invalid_codes),
        "degrade_reasons": reasons,
        "input_symbol_count": len(all_codes),
        "eligible_symbol_count": len(all_codes - invalid_codes),
        "dropped_symbol_count": len(invalid_codes),
        "missing_adj_factor_rows": missing_rows,
        "dropped_quote_rows": dropped_rows,
    }
    return eligible, meta


def _normalize_codes(values: Any) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values or []:
        code = str(value or "").strip().upper()
        if code and code not in seen:
            seen.add(code)
            out.append(code)
    return out


__all__ = ["field_panel", "load_quant_backtest_rows"]
