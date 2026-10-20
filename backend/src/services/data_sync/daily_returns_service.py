"""History-relative daily/market returns materialization — PA-5-7.

``risk_model_repository._load_return_histories`` (one call per risk-model build) recomputed,
over the full ~2.87M-row market panel, a per-stock daily log-return (LAG window) and a
cap-weighted market return — ~25s, dominated by the all-market panel + WindowAgg sort
(Codex EXPLAIN). This module materializes those values once into two plain tables so the
build reads them by an indexed window scan instead of the recompute.

口径 (architect blessed 2026-06-26, path 1 / history-relative, on Codex data):
- The refresh computes ``ret``/``market_ret`` over FULL history (no per-call lookback window),
  so the materialized values are window-INDEPENDENT. The old in-window LAG dropped each stock's
  window-first-day return (LAG NULL at the window edge) — a boundary artifact. Codex quantified
  the delta of a windowed read off these tables vs the old in-window query = exactly the
  window-first-day rows + one Case-B (suspend→resume) row, with **zero numerical drift on
  co-present days** — immaterial to factors/covariance. The materialized read is byte-identical
  to the *history-relative* on-the-fly computation (the new correctness gate).

Refresh strategy = FULL recompute (DELETE + INSERT…SELECT over full history), run off-peak
after the daily sync chain — same shape as ``data_coverage_summary``. A correct *incremental*
refresh (compute only the new trade date) would need each stock's prior-quote ``adj_close`` to
chain the LAG across suspensions (Case B); that needs an ``adj_close`` chaining column not in
the blessed schema, so it is deferred — the full recompute is simple, always correct, and moves
the 25s off the risk-model-build hot path (the goal). The 25s now runs once/day off-peak.

The two refresh statements reproduce ``_load_return_histories``'s ``quote_panel → returns →
market`` formulas verbatim, minus the date window (that is the only intended difference).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

from sqlalchemy import text

from src.infrastructure.postgres import fetch_all, session_scope
from src.repositories.risk_model_repository_parts.factor_returns import (
    ATTRIBUTION_MARKET_RETURNS_QUERY_VERSION,
)
from src.services.account.attribution_input_version_service import (
    ATTRIBUTION_MARKET_RETURNS_DOMAIN,
    finalize_input_generation_in_session,
)


# daily_returns := the history-relative `returns` CTE (per-stock LAG log-return + turnover),
# over full history. ret is NULL for each stock's first-ever day (LAG NULL) — stored as-is.
_REFRESH_DAILY_RETURNS = """
    INSERT INTO daily_returns (ts_code, trade_date, ret, turnover_rate, total_mv, pe_ttm, pb, ps_ttm, volume_ratio, updated_at)
    WITH quote_panel AS (
        SELECT
            q.ts_code,
            q.trade_date,
            q.close::double precision * af.adj_factor::double precision AS adj_close,
            b.turnover_rate::double precision AS turnover_rate,
            b.total_mv::double precision AS total_mv,
            b.pe_ttm::double precision AS pe_ttm,
            b.pb::double precision AS pb,
            b.ps_ttm::double precision AS ps_ttm,
            b.volume_ratio::double precision AS volume_ratio
        FROM ts_daily_quotes q
        JOIN ts_adj_factors af
          ON af.ts_code = q.ts_code AND af.trade_date = q.trade_date
        LEFT JOIN ts_daily_basic b
          ON b.ts_code = q.ts_code AND b.trade_date = q.trade_date
        WHERE q.close > 0
          AND af.adj_factor > 0
    )
    SELECT
        ts_code,
        trade_date,
        -- 口径=日**对数**收益(RM 链专用:协方差/因子收益回归/特异/归因需逐日可加)。
        -- 勿与简单链(equity P&L、因子 IC 的 fwd_return)跨口径对比;EXP(SUM(ret))-1 才等于简单累计。
        LN(adj_close / NULLIF(LAG(adj_close) OVER (PARTITION BY ts_code ORDER BY trade_date), 0)) AS ret,
        turnover_rate,
        total_mv,
        pe_ttm,
        pb,
        ps_ttm,
        volume_ratio,
        now() AS updated_at
    FROM quote_panel
"""

# market_returns := the history-relative `market` CTE (cap-weighted market log-return per date),
# matching _load_return_histories' market (LEFT-joined total_mv, filtered NULL/<=0 in the aggregate).
_REFRESH_MARKET_RETURNS = """
    INSERT INTO market_returns (trade_date, market_ret, updated_at)
    WITH quote_panel AS (
        SELECT
            q.ts_code,
            q.trade_date,
            q.close::double precision * af.adj_factor::double precision AS adj_close,
            b.total_mv::double precision AS total_mv
        FROM ts_daily_quotes q
        JOIN ts_adj_factors af
          ON af.ts_code = q.ts_code AND af.trade_date = q.trade_date
        LEFT JOIN ts_daily_basic b
          ON b.ts_code = q.ts_code AND b.trade_date = q.trade_date
        WHERE q.close > 0
          AND af.adj_factor > 0
    ),
    returns AS (
        SELECT
            ts_code,
            trade_date,
            total_mv,
            LN(adj_close / NULLIF(LAG(adj_close) OVER (PARTITION BY ts_code ORDER BY trade_date), 0)) AS ret
        FROM quote_panel
    )
    SELECT
        trade_date,
        SUM(ret * total_mv) / NULLIF(SUM(total_mv), 0) AS market_ret,
        now() AS updated_at
    FROM returns
    WHERE ret IS NOT NULL
      AND total_mv IS NOT NULL
      AND total_mv > 0
    GROUP BY trade_date
"""

# Attribution uses a stricter continuous-market-session rule than the generic
# history-relative market return.  Rebuild this small primitive in the same
# transaction as daily_returns so request readers never observe a half refresh.
_REFRESH_ATTRIBUTION_MARKET_RETURNS = f"""
    INSERT INTO attribution_market_returns (
        trade_date,
        prior_trade_date,
        market_ret,
        sample_count,
        query_version,
        updated_at
    )
    WITH open_days AS (
        SELECT
            cal_date::date AS trade_date,
            LAG(cal_date::date) OVER (ORDER BY cal_date) AS prior_trade_date
        FROM trade_calendar
        WHERE exchange = 'SSE'
          AND CAST(is_open AS text) IN ('1', 't', 'true')
    ),
    eligible AS (
        SELECT
            open_day.trade_date,
            open_day.prior_trade_date,
            current_row.ret::double precision AS ret,
            current_row.total_mv::double precision AS total_mv
        FROM open_days open_day
        JOIN daily_returns current_row
          ON current_row.trade_date = open_day.trade_date
        JOIN daily_returns prior_row
          ON prior_row.ts_code = current_row.ts_code
         AND prior_row.trade_date = open_day.prior_trade_date
        WHERE open_day.prior_trade_date IS NOT NULL
          AND current_row.ret IS NOT NULL
          AND current_row.total_mv IS NOT NULL
          AND current_row.total_mv > 0
    )
    SELECT
        trade_date,
        prior_trade_date,
        SUM(ret * total_mv) / NULLIF(SUM(total_mv), 0) AS market_ret,
        COUNT(*)::integer AS sample_count,
        '{ATTRIBUTION_MARKET_RETURNS_QUERY_VERSION}' AS query_version,
        now() AS updated_at
    FROM eligible
    GROUP BY trade_date, prior_trade_date
    HAVING COUNT(*) > 0
"""


def refresh_daily_returns(
    *, checkpoint: Callable[[str], None] | None = None
) -> dict[str, Any]:
    """Full recompute of daily_returns + derived market primitives.

    DELETE-then-INSERT (snapshot, not upsert) so dropped codes/dates disappear instead
    of lingering stale. ``daily_returns`` and the attribution primitive share one
    transaction; the generic ``market_returns`` keeps its existing second transaction.
    NOT a request-path call — the full LAG window over all history is the same ~25s
    scan that this materialization moves off the risk-model-build hot path.
    """
    counts: dict[str, int] = {}
    if checkpoint is not None:
        checkpoint("research_snapshot.daily_returns.before_daily_persist")
    with session_scope() as session:
        session.execute(text("DELETE FROM daily_returns"))
        result = session.execute(text(_REFRESH_DAILY_RETURNS))
        counts["daily_returns"] = int(getattr(result, "rowcount", 0) or 0)
        session.execute(text("DELETE FROM attribution_market_returns"))
        result = session.execute(text(_REFRESH_ATTRIBUTION_MARKET_RETURNS))
        counts["attribution_market_returns"] = int(getattr(result, "rowcount", 0) or 0)
        finalize_input_generation_in_session(
            session,
            domain=ATTRIBUTION_MARKET_RETURNS_DOMAIN,
            # The other market/risk domains carry the source date.  This full
            # rebuild has no bounded target argument, so retaining the prior
            # marker is more honest than adding a request-time MAX scan.
            data_as_of=None,
        )
    if checkpoint is not None:
        checkpoint("research_snapshot.daily_returns.before_market_persist")
    with session_scope() as session:
        session.execute(text("DELETE FROM market_returns"))
        result = session.execute(text(_REFRESH_MARKET_RETURNS))
        counts["market_returns"] = int(getattr(result, "rowcount", 0) or 0)
    return {"refreshed": counts, "refreshed_at": datetime.now().isoformat(timespec="seconds")}


def daily_returns_status() -> dict[str, Any]:
    """Ops/freshness view: row counts + latest materialized date + last refresh (stale visibility)."""
    rows = fetch_all(
        """
        SELECT 'daily_returns' AS table_name, COUNT(*) AS rows,
               MAX(trade_date) AS latest_data, MAX(updated_at) AS last_refreshed
        FROM daily_returns
        UNION ALL
        SELECT 'market_returns', COUNT(*), MAX(trade_date), MAX(updated_at)
        FROM market_returns
        UNION ALL
        SELECT 'attribution_market_returns', COUNT(*), MAX(trade_date), MAX(updated_at)
        FROM attribution_market_returns
        """,
    )
    return {
        str(r["table_name"]): {
            "rows": int(r["rows"] or 0),
            "latest_data": r["latest_data"].isoformat() if r.get("latest_data") else None,
            "last_refreshed": r["last_refreshed"].isoformat() if r.get("last_refreshed") else None,
        }
        for r in rows
    }
