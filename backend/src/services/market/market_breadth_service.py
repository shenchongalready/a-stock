"""任务④: /analytics/market/breadth — single-day full-market advance/decline + limit breadth.

Aggregates one trade day of ``ts_daily_quotes`` (advancing/declining/unchanged + total) and joins
the Tushare-authoritative ``ts_daily_limits`` for limit-up/down counts (``close >= up_limit`` /
``close <= down_limit`` — the limit prices already encode board/ST/rounding/新股豁免).

DE-FAB coverage signal: ``limit_rows`` = how many breadth participants actually matched a limit
row, ``limit_data_status`` ∈ {ok, partial, missing} — so the frontend never presents a partial
limit backfill as a full-market count.

DM-3: the single-day aggregate filters ``WHERE trade_date = :d`` (chunk exclusion at execution),
but planning still locks every ``ts_daily_quotes`` chunk; at endpoint QPS that is well within the
shared lock table — NOT pre-optimized (materialize only if concurrency proves it a problem). The
``ts_daily_limits`` companion is a plain table, so the JOIN adds one relation lock, not chunk fan-out.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from src.infrastructure.postgres import fetch_one, fetch_val
from src.utils.dates import flexible_date_value as _date_value


# Boundary: ``pct_chg IS NOT NULL`` excludes 新股首日 (no pre_close → no advance/decline meaning,
# and the first trading day is limit-exempt anyway). Keeps the invariant
# ``advancing + declining + unchanged == total``. Suspended stocks have no quote row → not counted.
_BREADTH_SQL = """
    SELECT
        count(*) FILTER (WHERE q.pct_chg > 0) AS advancing,
        count(*) FILTER (WHERE q.pct_chg < 0) AS declining,
        count(*) FILTER (WHERE q.pct_chg = 0) AS unchanged,
        count(*) FILTER (WHERE l.up_limit IS NOT NULL AND q.close >= l.up_limit) AS limit_up,
        count(*) FILTER (WHERE l.down_limit IS NOT NULL AND q.close <= l.down_limit) AS limit_down,
        count(*) AS total,
        count(*) FILTER (WHERE l.ts_code IS NOT NULL) AS limit_rows
    FROM ts_daily_quotes q
    LEFT JOIN ts_daily_limits l
      ON l.ts_code = q.ts_code AND l.trade_date = q.trade_date
    WHERE q.trade_date = :trade_date
      AND q.pct_chg IS NOT NULL
"""


def compute_market_breadth(*, date: str | None = None) -> dict[str, Any]:
    """Breadth for ``date`` (default: latest trade date with quotes)."""
    if date:
        trade_date = _date_value(date)
        if trade_date is None:
            raise ValueError(f"invalid date: {date}")
    else:
        trade_date = _latest_trade_date()
    if trade_date is None:
        return _empty_breadth(None)

    row = fetch_one(_BREADTH_SQL, {"trade_date": trade_date}) or {}
    advancing = int(row.get("advancing") or 0)
    declining = int(row.get("declining") or 0)
    total = int(row.get("total") or 0)
    limit_rows = int(row.get("limit_rows") or 0)
    return {
        "trade_date": trade_date.isoformat(),
        "advancing": advancing,
        "declining": declining,
        "unchanged": int(row.get("unchanged") or 0),
        "limit_up": int(row.get("limit_up") or 0),
        "limit_down": int(row.get("limit_down") or 0),
        "total": total,
        "adv_dec_ratio": round(advancing / declining, 4) if declining else None,
        "limit_rows": limit_rows,
        "limit_data_status": _limit_data_status(limit_rows=limit_rows, total=total),
    }


def _latest_trade_date() -> date | None:
    # full-market synced day (mirrors store.latest_synced_market_date) — NOT MAX(ts_daily_quotes),
    # which a single on-demand stock row can prop forward to a false-fresh, near-empty day.
    return fetch_val("SELECT MAX(trade_date) FROM data_sync_progress WHERE dataset = 'daily' AND status = 'OK'")


def _limit_data_status(*, limit_rows: int, total: int) -> str:
    """ok = every participant has a limit row; partial = some; missing = none."""
    if limit_rows <= 0:
        return "missing"
    if limit_rows >= total:
        return "ok"
    return "partial"


def _empty_breadth(trade_date: date | None) -> dict[str, Any]:
    return {
        "trade_date": trade_date.isoformat() if trade_date else None,
        "advancing": 0,
        "declining": 0,
        "unchanged": 0,
        "limit_up": 0,
        "limit_down": 0,
        "total": 0,
        "adv_dec_ratio": None,
        "limit_rows": 0,
        "limit_data_status": "missing",
    }
