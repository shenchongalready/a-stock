from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from src.infrastructure.postgres import fetch_val, session_scope  # fetch_val=测试 mock 靶(validation_rows 两窗测 patch vm.fetch_val)·勿删
from src.repositories.timescale_common import _date_value, _float_value, _sql

class TimescaleHistoricalValidationMixin:
    def latest_daily_basic_for_codes(self, *, ts_codes: list[str], limit: int = 50) -> list[dict[str, Any]]:
        codes = sorted({str(code).upper() for code in ts_codes if code})
        if not codes:
            return []
        with session_scope() as session:
            rows = session.execute(
                _sql(
                    """
                    SELECT b.*
                    FROM unnest(CAST(:ts_codes AS text[])) AS requested(ts_code)
                    JOIN LATERAL (
                        SELECT daily.ts_code, daily.trade_date, daily.close, daily.turnover_rate,
                               daily.turnover_rate_f, daily.volume_ratio, daily.pe, daily.pe_ttm,
                               daily.pb, daily.ps, daily.ps_ttm, daily.dv_ratio, daily.dv_ttm,
                               daily.total_share, daily.float_share, daily.free_share,
                               daily.total_mv, daily.circ_mv
                        FROM ts_daily_basic daily
                        WHERE daily.ts_code = requested.ts_code
                        ORDER BY daily.trade_date DESC
                        LIMIT 1
                    ) b ON TRUE
                    ORDER BY b.total_mv DESC NULLS LAST
                    LIMIT :limit
                    """
                ),
                {"ts_codes": codes, "limit": int(limit)},
            ).mappings().all()
        return [dict(row) for row in rows]

    def daily_basic_history_for_codes(self, *, ts_codes: list[str], start_date: str) -> list[dict[str, Any]]:
        """一次批量拉全持仓近 N 期估值列(pe_ttm/pb/ps_ttm/dv_ttm),供组合估值分位 Python 端分组算。

        禁 per-股 N+1:ts_code = ANY(:ts_codes) + trade_date >= :start_date 单查。
        """
        codes = [str(code).upper() for code in ts_codes if code]
        if not codes:
            return []
        with session_scope() as session:
            rows = session.execute(
                _sql(
                    """
                    SELECT ts_code, trade_date, pe_ttm, pb, ps_ttm, dv_ttm
                    FROM ts_daily_basic
                    WHERE ts_code = ANY(:ts_codes)
                      AND trade_date >= :start_date
                    ORDER BY ts_code, trade_date DESC
                    """
                ),
                {"ts_codes": codes, "start_date": start_date},
            ).mappings().all()
        return [dict(row) for row in rows]

    def daily_basic_peers_by_industry(self, *, industry: str, limit: int = 10) -> list[dict[str, Any]]:
        if not str(industry or "").strip():
            return []
        with session_scope() as session:
            rows = session.execute(
                _sql(
                    """
                    SELECT m.ts_code, m.name, b.pe_ttm, b.pb, b.total_mv, b.ps_ttm, b.dv_ttm
                    FROM stock_metadata m
                    JOIN LATERAL (
                        SELECT pe_ttm, pb, total_mv, ps_ttm, dv_ttm
                        FROM ts_daily_basic db
                        WHERE db.ts_code = m.ts_code
                        ORDER BY db.trade_date DESC
                        LIMIT 1
                    ) b ON TRUE
                    WHERE m.industry = :industry
                      AND (m.status = 'L' OR m.status IS NULL)
                    ORDER BY b.total_mv DESC NULLS LAST
                    LIMIT :limit
                    """
                ),
                {"industry": str(industry), "limit": int(limit)},
            ).mappings().all()
        return [dict(row) for row in rows]

    def validation_rows(
        self,
        *,
        source: str,
        column: str | None = None,
        lookback: int | None = None,
        horizon_days: int,
        window_days: int,
        sample_limit: int,
        statement_timeout: str = "20s",
    ) -> list[dict[str, Any]]:
        allowed_columns = {"pe_ttm", "pb", "ps_ttm", "turnover_rate", "volume_ratio"}
        params: dict[str, Any] = {
            "horizon_offset": max(0, int(horizon_days) - 1),
            "start_date": self._analysis_window_start(
                window_days=int(window_days),
                horizon_days=int(horizon_days),
                lookback_days=int(lookback or 0),
            ),
            "candidate_limit": min(max(int(sample_limit) * 10, int(sample_limit)), 300_000),
            "sample_limit": int(sample_limit),
            "future_days": max(15, int(horizon_days) * 4 + 10),
            "past_days": max(30, int(lookback or 0) * 4 + 10),
        }
        latest_date = self.latest_synced_market_date()
        params["validation_end"] = latest_date or date.today()
        params["validation_cutoff"] = params["validation_end"] - timedelta(days=max(1, int(horizon_days)) * 2)
        if source == "daily_basic":
            if column not in allowed_columns:
                raise ValueError(f"unsupported daily_basic validation column: {column}")
            # 任务: daily_returns now carries the same-day basic factor columns (pe_ttm/pb/ps_ttm/
            # turnover_rate/volume_ratio) + total_mv, so factor_value reads straight off d.<column> and
            # fwd_return = EXP(Σ ret over the leading :horizon trading days) − 1 (the same w_future as the
            # daily_quotes variant) — NO ts_daily_basic / ts_daily_quotes / LATERAL at all. {column} is
            # whitelisted by allowed_columns above (no injection). future_count=:horizon reproduces the
            # old qf INNER JOIN (full horizon window); factor_value IS NOT NULL the old candidates filter;
            # the daily_returns row existing implies the same-day quote (q0) existed (it traded).
            params["horizon"] = max(1, int(horizon_days))
            statement = f"""
                WITH returns_window AS (
                    SELECT
                        d.ts_code,
                        d.trade_date,
                        d.{column} AS factor_value,
                        d.total_mv,
                        EXP(SUM(d.ret) OVER w_future) - 1 AS fwd_return,
                        COUNT(d.ret) OVER w_future AS future_count
                    FROM daily_returns d
                    WHERE d.trade_date >= :start_date
                      AND d.trade_date <= :validation_end
                    WINDOW w_future AS (
                        PARTITION BY d.ts_code ORDER BY d.trade_date
                        ROWS BETWEEN 1 FOLLOWING AND :horizon FOLLOWING
                    )
                ),
                candidates AS MATERIALIZED (
                    SELECT rw.ts_code, rw.trade_date, rw.factor_value, rw.total_mv, rw.fwd_return
                    FROM returns_window rw
                    WHERE rw.factor_value IS NOT NULL
                      AND rw.trade_date <= :validation_cutoff
                      AND rw.future_count = :horizon
                    ORDER BY rw.trade_date DESC
                    LIMIT :sample_limit
                )
                SELECT
                    c.trade_date,
                    c.ts_code,
                    c.factor_value,
                    c.total_mv,
                    m.industry,
                    c.fwd_return
                FROM candidates c
                LEFT JOIN stock_metadata m ON m.ts_code = c.ts_code
                ORDER BY c.trade_date DESC
            """
        elif source == "daily_quotes":
            # 任务 (修向 A): daily_returns window replaces the qp/qf price LATERAL lookups (~91% of
            # the hot path). factor_value = EXP(Σ ret over the trailing :lookback trading days) − 1,
            # fwd_return = EXP(Σ ret over the leading :horizon trading days) − 1 — telescoping log
            # returns are == the old adj_close ratios (≤1e-9 float tolerance; daily_returns.ret is
            # full double precision). 口径: pure trading-day count (matches validation_daily_stats
            # LAG/LEAD), dropping the old natural-day window bound — diverges only for heavily-
            # suspended stocks where the L-th/H-th trading day lies beyond past_days/future_days
            # (architect-blessed pending the divergence count). COUNT(ret)=:lookback/:horizon
            # reproduces the old INNER-JOIN drop AND guards the first-day NULL ret (no silent
            # undercount: a window containing the NULL fails the count filter and is dropped).
            params["lookback_preceding"] = max(0, int(lookback or 0) - 1)
            params["lookback"] = max(1, int(lookback or 0))
            params["horizon"] = max(1, int(horizon_days))
            statement = """
                WITH returns_window AS (
                    SELECT
                        d.ts_code,
                        d.trade_date,
                        d.total_mv,
                        EXP(SUM(d.ret) OVER w_past) - 1 AS factor_value,
                        COUNT(d.ret) OVER w_past AS past_count,
                        EXP(SUM(d.ret) OVER w_future) - 1 AS fwd_return,
                        COUNT(d.ret) OVER w_future AS future_count
                    FROM daily_returns d
                    WHERE d.trade_date >= :start_date
                      AND d.trade_date <= :validation_end
                    WINDOW
                        w_past AS (
                            PARTITION BY d.ts_code ORDER BY d.trade_date
                            ROWS BETWEEN :lookback_preceding PRECEDING AND CURRENT ROW
                        ),
                        w_future AS (
                            PARTITION BY d.ts_code ORDER BY d.trade_date
                            ROWS BETWEEN 1 FOLLOWING AND :horizon FOLLOWING
                        )
                ),
                candidates AS MATERIALIZED (
                    -- filter + LIMIT FIRST, so industry (stock_metadata) is joined to ~sample_limit
                    -- rows below, not the full ~1.4M-row window. MATERIALIZED is an optimization fence:
                    -- it keeps the planner from inlining this CTE and pushing the metadata join (or the
                    -- LIMIT) down around the window computation.
                    SELECT rw.ts_code, rw.trade_date, rw.total_mv, rw.factor_value, rw.fwd_return
                    FROM returns_window rw
                    WHERE rw.trade_date <= :validation_cutoff
                      AND rw.past_count = :lookback
                      AND rw.future_count = :horizon
                    ORDER BY rw.trade_date DESC
                    LIMIT :sample_limit
                )
                SELECT
                    c.trade_date,
                    c.ts_code,
                    m.industry,
                    c.total_mv,
                    c.factor_value,
                    c.fwd_return
                FROM candidates c
                LEFT JOIN stock_metadata m ON m.ts_code = c.ts_code
                -- total_mv now lives in daily_returns (same-day, carried in at refresh time) → read
                -- it straight off c. NO basic-table join at all: no chunk fan-out, no full-table
                -- hash, no per-row LATERAL (replaces the db join entirely).
                ORDER BY c.trade_date DESC
            """
        else:
            raise ValueError(f"unsupported validation source: {source}")
        with session_scope() as session:
            session.execute(_sql("SET LOCAL jit = off"))
            # Parametrized (injection-safe) transaction-local timeout: the request path keeps the
            # protective default ('20s'); the off-peak refresh passes a longer bound so the
            # validation runs to completion and fills the cache (the daily_returns window rewrite
            # should make this far faster — refresh value re-tuned after Codex measures latency).
            session.execute(
                _sql("SELECT set_config('statement_timeout', :statement_timeout, true)"),
                {"statement_timeout": statement_timeout},
            )
            rows = session.execute(_sql(statement), params).mappings().all()
        return [dict(row) for row in rows]

    def validation_daily_stats(
        self,
        *,
        source: str,
        column: str | None = None,
        lookback: int | None = None,
        horizon_days: int,
        window_days: int,
        quantiles: int = 5,
        min_samples_per_date: int = 20,
        higher_is_better: bool = True,
    ) -> list[dict[str, Any]]:
        allowed_columns = {"pe_ttm", "pb", "ps_ttm", "turnover_rate", "volume_ratio"}
        latest_date = self.latest_synced_market_date()
        validation_end = latest_date or date.today()
        data_start = self._analysis_window_start(
            window_days=int(window_days),
            horizon_days=int(horizon_days),
            lookback_days=int(lookback or 0),
        )
        factor_start = validation_end - timedelta(days=max(1, int(window_days)))
        validation_cutoff = validation_end - timedelta(days=max(1, int(horizon_days)) * 2)
        params: dict[str, Any] = {
            "data_start": data_start,
            "factor_start": factor_start,
            "validation_cutoff": validation_cutoff,
            "validation_end": validation_end,
            "horizon_days": max(1, int(horizon_days)),
            "lookback_days": max(1, int(lookback or 1)),
            "quantiles": max(2, int(quantiles)),
            "min_samples_per_date": max(1, int(min_samples_per_date)),
            "higher_is_better": bool(higher_is_better),
        }
        if source == "daily_basic":
            if column not in allowed_columns:
                raise ValueError(f"unsupported daily_basic validation column: {column}")
            factor_expr = (
                f"(CASE WHEN :higher_is_better THEN db.{column} ELSE -db.{column} END)::double precision"
            )
            statement = f"""
                WITH quote_window AS (
                    SELECT
                        q.ts_code,
                        q.trade_date,
                        q.close * COALESCE(a.adj_factor, 1) AS adj_close,
                        LEAD(q.close * COALESCE(a.adj_factor, 1), :horizon_days)
                            OVER (PARTITION BY q.ts_code ORDER BY q.trade_date) AS future_close
                    FROM ts_daily_quotes q
                    LEFT JOIN ts_adj_factors a
                      ON a.ts_code = q.ts_code
                     AND a.trade_date = q.trade_date
                    WHERE q.trade_date >= :data_start
                      AND q.trade_date <= :validation_end
                      AND q.close IS NOT NULL
                      AND q.close > 0
                ),
                base AS (
                    SELECT
                        db.trade_date,
                        db.ts_code,
                        {factor_expr} AS signal,
                        -- 口径=**简单**前瞻收益(IC 标签)。rank_ic 对口径不变;ic(Pearson)链内自洽、勿跨对数 RM 比。
                        ((qw.future_close - qw.adj_close) / qw.adj_close)::double precision AS fwd_return
                    FROM ts_daily_basic db
                    JOIN quote_window qw
                      ON qw.ts_code = db.ts_code
                     AND qw.trade_date = db.trade_date
                    WHERE db.{column} IS NOT NULL
                      AND db.trade_date >= :factor_start
                      AND db.trade_date <= :validation_cutoff
                      AND qw.future_close IS NOT NULL
                      AND qw.adj_close > 0
                ),
                ranked AS (
                    SELECT
                        trade_date,
                        signal,
                        fwd_return,
                        RANK() OVER (PARTITION BY trade_date ORDER BY signal) AS signal_rank,
                        RANK() OVER (PARTITION BY trade_date ORDER BY fwd_return) AS return_rank,
                        NTILE(:quantiles) OVER (PARTITION BY trade_date ORDER BY signal DESC) AS bucket
                    FROM base
                    WHERE fwd_return IS NOT NULL
                )
                SELECT
                    trade_date,
                    COUNT(*)::integer AS samples,
                    CORR(signal, fwd_return) AS ic,
                    CORR(signal_rank::double precision, return_rank::double precision) AS rank_ic,
                    AVG(fwd_return) FILTER (WHERE bucket = 1) AS top_return,
                    AVG(fwd_return) FILTER (WHERE bucket = :quantiles) AS bottom_return
                FROM ranked
                GROUP BY trade_date
                HAVING COUNT(*) >= :min_samples_per_date
                ORDER BY trade_date
            """
        elif source == "daily_quotes":
            statement = """
                WITH quote_window AS (
                    SELECT
                        q.ts_code,
                        q.trade_date,
                        q.close * COALESCE(a.adj_factor, 1) AS adj_close,
                        LAG(q.close * COALESCE(a.adj_factor, 1), :lookback_days)
                            OVER (PARTITION BY q.ts_code ORDER BY q.trade_date) AS past_close,
                        LEAD(q.close * COALESCE(a.adj_factor, 1), :horizon_days)
                            OVER (PARTITION BY q.ts_code ORDER BY q.trade_date) AS future_close
                    FROM ts_daily_quotes q
                    LEFT JOIN ts_adj_factors a
                      ON a.ts_code = q.ts_code
                     AND a.trade_date = q.trade_date
                    WHERE q.trade_date >= :data_start
                      AND q.trade_date <= :validation_end
                      AND q.close IS NOT NULL
                      AND q.close > 0
                ),
                base AS (
                    SELECT
                        trade_date,
                        ts_code,
                        ((adj_close - past_close) / past_close)::double precision AS raw_signal,
                        -- 口径=**简单**前瞻收益(IC 标签)。rank_ic 对口径不变;ic(Pearson)链内自洽、勿跨对数 RM 比。
                        ((future_close - adj_close) / adj_close)::double precision AS fwd_return
                    FROM quote_window
                    WHERE trade_date >= :factor_start
                      AND trade_date <= :validation_cutoff
                      AND past_close IS NOT NULL
                      AND past_close > 0
                      AND future_close IS NOT NULL
                      AND adj_close > 0
                ),
                ranked AS (
                    SELECT
                        trade_date,
                        CASE WHEN :higher_is_better THEN raw_signal ELSE -raw_signal END AS signal,
                        fwd_return,
                        RANK() OVER (PARTITION BY trade_date ORDER BY CASE WHEN :higher_is_better THEN raw_signal ELSE -raw_signal END) AS signal_rank,
                        RANK() OVER (PARTITION BY trade_date ORDER BY fwd_return) AS return_rank,
                        NTILE(:quantiles) OVER (PARTITION BY trade_date ORDER BY CASE WHEN :higher_is_better THEN raw_signal ELSE -raw_signal END DESC) AS bucket
                    FROM base
                    WHERE raw_signal IS NOT NULL
                      AND fwd_return IS NOT NULL
                )
                SELECT
                    trade_date,
                    COUNT(*)::integer AS samples,
                    CORR(signal, fwd_return) AS ic,
                    CORR(signal_rank::double precision, return_rank::double precision) AS rank_ic,
                    AVG(fwd_return) FILTER (WHERE bucket = 1) AS top_return,
                    AVG(fwd_return) FILTER (WHERE bucket = :quantiles) AS bottom_return
                FROM ranked
                GROUP BY trade_date
                HAVING COUNT(*) >= :min_samples_per_date
                ORDER BY trade_date
            """
        else:
            raise ValueError(f"unsupported validation source: {source}")
        with session_scope() as session:
            session.execute(_sql("SET LOCAL jit = off"))
            session.execute(_sql("SET LOCAL statement_timeout = '60s'"))
            rows = session.execute(_sql(statement), params).mappings().all()
        return [dict(row) for row in rows]

    def list_factor_validation_daily_stats(
        self,
        *,
        factor: str,
        horizon_days: int,
        window_days: int,
        quantiles: int,
        min_samples_per_date: int,
        data_latest_date: date | None = None,
    ) -> list[dict[str, Any]]:
        latest = data_latest_date or self.latest_synced_market_date()
        if latest is None:
            return []
        with session_scope() as session:
            exists = session.execute(
                _sql("SELECT to_regclass('public.factor_validation_daily_stats')")
            ).scalar_one_or_none()
            if not exists:
                return []
            rows = session.execute(
                _sql(
                    """
                    SELECT trade_date, samples, ic, rank_ic, top_return, bottom_return, spread,
                           generated_at, data_latest_date, query_version
                    FROM factor_validation_daily_stats
                    WHERE factor = :factor
                      AND horizon_days = :horizon_days
                      AND window_days = :window_days
                      AND quantiles = :quantiles
                      AND min_samples_per_date = :min_samples_per_date
                      AND data_latest_date = :data_latest_date
                    ORDER BY trade_date
                    """
                ),
                {
                    "factor": factor,
                    "horizon_days": int(horizon_days),
                    "window_days": int(window_days),
                    "quantiles": int(quantiles),
                    "min_samples_per_date": int(min_samples_per_date),
                    "data_latest_date": latest,
                },
            ).mappings().all()
        return [dict(row) for row in rows]

    def list_factor_validation_daily_stats_batch(
        self,
        *,
        factors: list[str],
        horizon_days: int,
        windows: list[int],
        quantiles: int,
        min_samples_per_date: int,
        data_latest_date: date | None = None,
    ) -> list[dict[str, Any]]:
        """Batched read over many (factor, window_days) pairs.

        Equivalent to calling :meth:`list_factor_validation_daily_stats` once per
        (factor, window) with the same horizon/quantiles/min_samples/data_latest_date —
        only the ``factor`` and ``window_days`` filters widen to ``= ANY(...)``. Each row
        additionally carries ``factor``/``window_days``/``query_version`` so callers can
        regroup per pair and surface the stored calculation basis. Version is deliberately
        not a filter: the table primary key has overwrite semantics rather than parallel tracks.
        """
        latest = data_latest_date or self.latest_synced_market_date()
        if latest is None or not factors or not windows:
            return []
        with session_scope() as session:
            exists = session.execute(
                _sql("SELECT to_regclass('public.factor_validation_daily_stats')")
            ).scalar_one_or_none()
            if not exists:
                return []
            rows = session.execute(
                _sql(
                    """
                    SELECT factor, window_days, trade_date, samples, ic, rank_ic,
                           top_return, bottom_return, spread, generated_at, data_latest_date,
                           query_version
                    FROM factor_validation_daily_stats
                    WHERE factor = ANY(:factors)
                      AND horizon_days = :horizon_days
                      AND window_days = ANY(:windows)
                      AND quantiles = :quantiles
                      AND min_samples_per_date = :min_samples_per_date
                      AND data_latest_date = :data_latest_date
                    ORDER BY factor, window_days, trade_date
                    """
                ),
                {
                    "factors": [str(f) for f in factors],
                    "horizon_days": int(horizon_days),
                    "windows": [int(w) for w in windows],
                    "quantiles": int(quantiles),
                    "min_samples_per_date": int(min_samples_per_date),
                    "data_latest_date": latest,
                },
            ).mappings().all()
        return [dict(row) for row in rows]

    def upsert_factor_validation_daily_stats(
        self,
        *,
        factor: str,
        horizon_days: int,
        window_days: int,
        quantiles: int,
        min_samples_per_date: int,
        data_latest_date: date,
        rows: list[dict[str, Any]],
        query_version: str = "v1",
    ) -> int:
        payload = []
        for row in rows:
            trade_date = _date_value(row.get("trade_date"))
            if trade_date is None:
                continue
            top = _float_value(row.get("top_return"))
            bottom = _float_value(row.get("bottom_return"))
            spread = _float_value(row.get("spread"))
            if spread is None and top is not None and bottom is not None:
                spread = top - bottom
            payload.append(
                {
                    "factor": factor,
                    "horizon_days": int(horizon_days),
                    "window_days": int(window_days),
                    "quantiles": int(quantiles),
                    "min_samples_per_date": int(min_samples_per_date),
                    "data_latest_date": data_latest_date,
                    "query_version": str(query_version or "v1"),
                    "trade_date": trade_date,
                    "samples": int(row.get("samples") or 0),
                    "ic": _float_value(row.get("ic")),
                    "rank_ic": _float_value(row.get("rank_ic")),
                    "top_return": top,
                    "bottom_return": bottom,
                    "spread": spread,
                }
            )
        if not payload:
            return 0
        with session_scope() as session:
            for row in payload:
                session.execute(
                    _sql(
                        """
                        INSERT INTO factor_validation_daily_stats (
                            factor, horizon_days, window_days, quantiles, min_samples_per_date,
                            data_latest_date, query_version, trade_date, samples, ic, rank_ic,
                            top_return, bottom_return, spread, generated_at
                        )
                        VALUES (
                            :factor, :horizon_days, :window_days, :quantiles, :min_samples_per_date,
                            :data_latest_date, :query_version, :trade_date, :samples, :ic, :rank_ic,
                            :top_return, :bottom_return, :spread, now()
                        )
                        ON CONFLICT (
                            factor, horizon_days, window_days, quantiles, min_samples_per_date,
                            data_latest_date, trade_date
                        )
                        DO UPDATE SET
                            samples = EXCLUDED.samples,
                            ic = EXCLUDED.ic,
                            rank_ic = EXCLUDED.rank_ic,
                            top_return = EXCLUDED.top_return,
                            bottom_return = EXCLUDED.bottom_return,
                            spread = EXCLUDED.spread,
                            query_version = EXCLUDED.query_version,
                            generated_at = now()
                        """
                    ),
                    row,
                )
        return len(payload)

    def market_return_rows(self, *, window: int, sample_limit: int = 6000) -> list[dict[str, Any]]:
        latest_date = self.latest_synced_market_date()
        if latest_date is None:
            return []
        lookback_start = latest_date - timedelta(days=max(int(window) * 4, int(window) + 30, 90))
        with session_scope() as session:
            session.execute(_sql("SET LOCAL jit = off"))
            rows = session.execute(
                _sql(
                    """
                    WITH codes AS (
                        SELECT ts_code, trade_date, close, pct_chg
                        FROM ts_daily_quotes
                        WHERE trade_date = :latest_date
                          AND close IS NOT NULL
                          AND close > 0
                        LIMIT :sample_limit
                    )
                    SELECT c.ts_code, c.trade_date, c.close AS latest_close,
                           qp.close AS prev_close, c.pct_chg
                    FROM codes c
                    JOIN LATERAL (
                        SELECT close
                        FROM ts_daily_quotes q
                        WHERE q.ts_code = c.ts_code
                          AND q.trade_date < c.trade_date
                          AND q.trade_date >= :lookback_start
                          AND q.close IS NOT NULL
                          AND q.close > 0
                        ORDER BY q.trade_date DESC
                        OFFSET :window_offset
                        LIMIT 1
                    ) qp ON TRUE
                    """
                ),
                {
                    "window_offset": max(0, int(window) - 1),
                    "sample_limit": int(sample_limit),
                    "latest_date": latest_date,
                    "lookback_start": lookback_start,
                },
            ).mappings().all()
        return [dict(row) for row in rows]

    def style_spread_rows(self, *, window: int = 20, sample_limit: int = 6000) -> list[dict[str, Any]]:
        latest_date = self.latest_synced_market_date()
        if latest_date is None:
            return []
        lookback_start = latest_date - timedelta(days=max(int(window) * 4, int(window) + 30, 90))
        basic_start = latest_date - timedelta(days=14)
        with session_scope() as session:
            session.execute(_sql("SET LOCAL jit = off"))
            rows = session.execute(
                _sql(
                    """
                    WITH codes AS (
                        SELECT ts_code, trade_date, close
                        FROM ts_daily_quotes
                        WHERE trade_date = :latest_date
                          AND close IS NOT NULL
                          AND close > 0
                        LIMIT :sample_limit
                    )
                    SELECT c.ts_code, m.industry, c.close AS latest_close,
                           qp.close AS prev_close, b.total_mv, b.pe_ttm, b.pb
                    FROM codes c
                    JOIN LATERAL (
                        SELECT close
                        FROM ts_daily_quotes q
                        WHERE q.ts_code = c.ts_code
                          AND q.trade_date < c.trade_date
                          AND q.trade_date >= :lookback_start
                          AND q.close IS NOT NULL
                          AND q.close > 0
                        ORDER BY q.trade_date DESC
                        OFFSET :window_offset
                        LIMIT 1
                    ) qp ON TRUE
                    LEFT JOIN LATERAL (
                        SELECT total_mv, pe_ttm, pb
                        FROM ts_daily_basic db
                        WHERE db.ts_code = c.ts_code
                          AND db.trade_date <= c.trade_date
                          AND db.trade_date >= :basic_start
                        ORDER BY db.trade_date DESC
                        LIMIT 1
                    ) b ON TRUE
                    LEFT JOIN stock_metadata m ON m.ts_code = c.ts_code
                    """
                ),
                {
                    "window_offset": max(0, int(window) - 1),
                    "sample_limit": int(sample_limit),
                    "latest_date": latest_date,
                    "lookback_start": lookback_start,
                    "basic_start": basic_start,
                },
            ).mappings().all()
        return [dict(row) for row in rows]
