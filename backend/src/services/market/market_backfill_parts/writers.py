"""per-dataset fetch + write（GFS-R1 拆分，逐字搬自 market_backfill_service）。"""
from __future__ import annotations

from src.services.market.market_backfill_parts.common import *  # noqa: F401,F403


# ----- fetch / write per dataset --------------------------------------------

def _fetch_dataset(client: TushareClient, ds: str, trade_date: date) -> list[dict[str, Any]]:
    if ds == "daily":
        return client.daily_by_date(trade_date)
    if ds == "daily_basic":
        return client.daily_basic_by_date(trade_date)
    if ds == "fund_daily":
        return client.fund_daily_by_date(trade_date)
    if ds == "adj_factors":
        return client.adj_factor_by_date(trade_date)
    if ds == "stk_limit":
        return client.stk_limit_by_date(trade_date)
    if ds == "stock_fund_flow_daily":
        return client.moneyflow_by_date(trade_date)
    raise ValueError(f"unknown dataset: {ds}")


def _write_daily(trade_date: date, rows: list[dict[str, Any]]) -> int:
    _TIMESCALE_STORE.replace_daily_quotes_for_date(
        trade_date=trade_date,
        rows=[
            {
                "ts_code": r.get("ts_code"),
                "open": _to_dec(r.get("open")),
                "high": _to_dec(r.get("high")),
                "low": _to_dec(r.get("low")),
                "close": _to_dec(r.get("close")),
                "pre_close": _to_dec(r.get("pre_close")),
                "pct_chg": _to_dec(r.get("pct_chg")),
                "vol": _to_dec(r.get("vol")),
                "amount": _to_dec(r.get("amount")),
            }
            for r in rows
        ],
        ingest_batch_id=f"market_backfill:daily:{trade_date.isoformat()}",
        minimum_rows=DATASET_MIN_ROWS["daily"],
    )
    return len(rows)


def _write_daily_basic(trade_date: date, rows: list[dict[str, Any]]) -> int:
    _TIMESCALE_STORE.replace_daily_basic_for_date(
        trade_date=trade_date,
        rows=[
            {
                "ts_code": r.get("ts_code"),
                "close": _to_dec(r.get("close")),
                "turnover_rate": _to_dec(r.get("turnover_rate")),
                "turnover_rate_f": _to_dec(r.get("turnover_rate_f")),
                "volume_ratio": _to_dec(r.get("volume_ratio")),
                "pe": _to_dec(r.get("pe")),
                "pe_ttm": _to_dec(r.get("pe_ttm")),
                "pb": _to_dec(r.get("pb")),
                "ps": _to_dec(r.get("ps")),
                "ps_ttm": _to_dec(r.get("ps_ttm")),
                "dv_ratio": _to_dec(r.get("dv_ratio")),
                "dv_ttm": _to_dec(r.get("dv_ttm")),
                "total_share": _to_dec(r.get("total_share")),
                "float_share": _to_dec(r.get("float_share")),
                "free_share": _to_dec(r.get("free_share")),
                "total_mv": _to_dec(r.get("total_mv")),
                "circ_mv": _to_dec(r.get("circ_mv")),
            }
            for r in rows
        ],
        ingest_batch_id=f"market_backfill:daily_basic:{trade_date.isoformat()}",
        minimum_rows=DATASET_MIN_ROWS["daily_basic"],
    )
    return len(rows)


def _write_fund_daily(trade_date: date, rows: list[dict[str, Any]]) -> int:
    with session_scope() as session:
        session.execute(text("DELETE FROM fund_daily WHERE trade_date = :trade_date"), {"trade_date": trade_date})
        if not rows:
            return 0
        payload = [
            {
                "ts_code": r.get("ts_code"),
                "trade_date": trade_date,
                "open": _to_dec(r.get("open")),
                "high": _to_dec(r.get("high")),
                "low": _to_dec(r.get("low")),
                "close": _to_dec(r.get("close")),
                "pre_close": _to_dec(r.get("pre_close")),
                "change": _to_dec(r.get("change")),
                "pct_chg": _to_dec(r.get("pct_chg")),
                "vol": _to_dec(r.get("vol")),
                "amount": _to_dec(r.get("amount")),
            }
            for r in rows
        ]
        session.execute(
            text(
                """
                INSERT INTO fund_daily (
                    ts_code, trade_date, open, high, low, close, pre_close,
                    change, pct_chg, vol, amount
                )
                VALUES (
                    :ts_code, :trade_date, :open, :high, :low, :close, :pre_close,
                    :change, :pct_chg, :vol, :amount
                )
                """
            ),
            payload,
        )
        return len(payload)


def _write_adj_factors(trade_date: date, rows: list[dict[str, Any]]) -> int:
    return _TIMESCALE_STORE.upsert_adj_factors(
        [
            {
                "ts_code": r.get("ts_code"),
                "trade_date": _to_date(r.get("trade_date")) or trade_date,
                "adj_factor": _to_dec(r.get("adj_factor")),
            }
            for r in rows
        ],
        ingest_batch_id=f"market_incremental:adj_factors:{trade_date.isoformat()}",
    )


def _write_stk_limit(trade_date: date, rows: list[dict[str, Any]]) -> int:
    return _TIMESCALE_STORE.upsert_daily_limits(
        [
            {
                "ts_code": r.get("ts_code"),
                "trade_date": _to_date(r.get("trade_date")) or trade_date,
                "pre_close": _to_dec(r.get("pre_close")),
                "up_limit": _to_dec(r.get("up_limit")),
                "down_limit": _to_dec(r.get("down_limit")),
            }
            for r in rows
        ],
        ingest_batch_id=f"market_incremental:stk_limit:{trade_date.isoformat()}",
    )


def _write_stock_fund_flow_daily(trade_date: date, rows: list[dict[str, Any]]) -> int:
    points = []
    for row in rows:
        code = str(row.get("ts_code") or "").upper()
        if not code:
            continue
        normalized = normalize_tushare_moneyflow_row(code, row)
        normalized["trade_date"] = normalized.get("trade_date") or trade_date.isoformat()
        points.append(normalized)
    return _TIMESCALE_STORE.upsert_stock_fund_flows(
        points,
        ingest_batch_id=f"market_incremental:stock_fund_flow_daily:{trade_date.isoformat()}",
    )


_WRITER = {
    "daily": _write_daily,
    "daily_basic": _write_daily_basic,
    "fund_daily": _write_fund_daily,
    "adj_factors": _write_adj_factors,
    "stk_limit": _write_stk_limit,
    "stock_fund_flow_daily": _write_stock_fund_flow_daily,
}


__all__ = [
    "_fetch_dataset", "_write_daily", "_write_daily_basic", "_write_fund_daily",
    "_write_adj_factors", "_write_stk_limit", "_write_stock_fund_flow_daily", "_WRITER",
]
