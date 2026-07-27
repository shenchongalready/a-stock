"""Batch qfq market loader for the factor zoo.

The query keeps one round trip, anchors qfq at each symbol's last bar inside
the requested window, and returns diagnostics for whole-symbol exclusion when
any quote row lacks an adjustment factor.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any

from src.infrastructure.postgres import fetch_all
from src.utils.coercion import to_float
from src.utils.market_units import vwap_from_amount_vol


logger = logging.getLogger(__name__)


def load_qfq_market_rows(
    *,
    ts_codes: list[str] | None,
    start_date: date,
    end_date: date,
    lookback_days: int,
    max_symbols: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lookback_start = start_date - timedelta(days=max(1, int(lookback_days)))
    params: dict[str, Any] = {
        "lookback_start": lookback_start,
        "end_date": end_date,
        "limit": max(100, min(int(max_symbols or 500) * 1200, 500_000)),
    }
    where = ["q.trade_date BETWEEN :lookback_start AND :end_date", "q.close IS NOT NULL"]
    normalized = _normalize_codes(ts_codes)
    if normalized:
        where.append("q.ts_code = ANY(:ts_codes)")
        params["ts_codes"] = normalized
    else:
        where.append(
            """
            q.ts_code IN (
                SELECT ts_code
                FROM ts_daily_quotes
                WHERE trade_date BETWEEN :lookback_start AND :end_date
                GROUP BY ts_code
                ORDER BY MAX(trade_date) DESC, ts_code
                LIMIT :max_symbols
            )
            """
        )
        params["max_symbols"] = max(1, min(int(max_symbols or 500), 5000))

    rows = fetch_all(
        f"""
        WITH joined AS (
            SELECT
                q.ts_code,
                q.trade_date,
                q.open::double precision AS raw_open,
                q.high::double precision AS raw_high,
                q.low::double precision AS raw_low,
                q.close::double precision AS raw_close,
                q.vol::double precision AS volume,
                q.amount::double precision AS amount,
                af.adj_factor::double precision AS adj_factor,
                db.turnover_rate::double precision AS turnover_rate,
                db.pe_ttm::double precision AS pe_ttm,
                db.pb::double precision AS pb,
                db.ps_ttm::double precision AS ps_ttm
            FROM ts_daily_quotes q
            LEFT JOIN (
                SELECT ts_code, trade_date, adj_factor
                FROM ts_adj_factors
                WHERE trade_date BETWEEN :lookback_start AND :end_date
            ) af
              ON af.ts_code = q.ts_code AND af.trade_date = q.trade_date
            LEFT JOIN (
                SELECT ts_code, trade_date, turnover_rate, pe_ttm, pb, ps_ttm
                FROM ts_daily_basic
                WHERE trade_date BETWEEN :lookback_start AND :end_date
            ) db
              ON db.ts_code = q.ts_code AND db.trade_date = q.trade_date
            WHERE {" AND ".join(where)}
            ORDER BY q.trade_date, q.ts_code
            LIMIT :limit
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
            ts_code,
            trade_date,
            raw_open * adj_factor / NULLIF(anchor_adj_factor, 0) AS open,
            raw_high * adj_factor / NULLIF(anchor_adj_factor, 0) AS high,
            raw_low * adj_factor / NULLIF(anchor_adj_factor, 0) AS low,
            raw_close * adj_factor / NULLIF(anchor_adj_factor, 0) AS close,
            volume,
            amount,
            turnover_rate,
            pe_ttm,
            pb,
            ps_ttm,
            adj_factor AS _adj_factor,
            anchor_adj_factor AS _anchor_adj_factor
        FROM anchored
        ORDER BY trade_date, ts_code
        """,
        params,
    )
    return _exclude_incomplete_symbols(rows)


def _exclude_incomplete_symbols(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    all_codes = {str(row.get("ts_code") or "").upper() for row in rows if row.get("ts_code")}
    missing_rows = sum(1 for row in rows if to_float(row.get("_adj_factor")) in (None, 0))
    invalid_codes = {
        str(row.get("ts_code") or "").upper()
        for row in rows
        if to_float(row.get("_adj_factor")) in (None, 0)
        or to_float(row.get("_anchor_adj_factor")) in (None, 0)
    }
    eligible: list[dict[str, Any]] = []
    dropped_rows = 0
    for row in rows:
        code = str(row.get("ts_code") or "").upper()
        if code in invalid_codes:
            dropped_rows += 1
            continue
        cleaned = {key: value for key, value in row.items() if not key.startswith("_")}
        raw_vwap = vwap_from_amount_vol(row.get("amount"), row.get("volume"), market="equity_cn")
        adj_factor = to_float(row.get("_adj_factor"))
        anchor = to_float(row.get("_anchor_adj_factor"))
        adjustment_ratio = adj_factor / anchor if adj_factor and anchor else None
        cleaned["vwap_adjustment_ratio"] = adjustment_ratio
        cleaned["vwap"] = raw_vwap * adjustment_ratio if raw_vwap is not None and adjustment_ratio is not None else None
        eligible.append(cleaned)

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
        logger.warning("factor zoo qfq degraded: %s sample=%s", reason, sample)

    meta = {
        "price_basis": "qfq",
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


__all__ = ["load_qfq_market_rows"]
