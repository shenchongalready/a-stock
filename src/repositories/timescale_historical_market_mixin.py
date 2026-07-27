from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from src.infrastructure.postgres import fetch_all, fetch_val, session_scope
from src.infrastructure.sql_identifiers import require_column, require_table

class TimescaleHistoricalMarketMixin:
    def quote_table(self) -> str:
        return "ts_daily_quotes"

    def daily_basic_table(self) -> str:
        return "ts_daily_basic"

    def adj_factor_table(self) -> str:
        return "ts_adj_factors"

    def stock_fund_flow_table(self) -> str:
        return "ts_stock_fund_flows"

    def stock_fund_flow_minute_table(self) -> str:
        return "ts_stock_fund_flow_minutes"

    def ths_hot_stock_table(self) -> str:
        return "ts_ths_hot_stocks"

    def dragon_tiger_table(self) -> str:
        return "ts_dragon_tiger_details"

    def count_quotes(self, *, ts_code: str | None = None, start: date | None = None, end: date | None = None) -> int:
        where: list[str] = []
        params: dict[str, Any] = {}
        if ts_code:
            where.append("ts_code = :ts_code")
            params["ts_code"] = ts_code.upper()
        if start:
            where.append("trade_date >= :start")
            params["start"] = start
        if end:
            where.append("trade_date <= :end")
            params["end"] = end
        query = "SELECT COUNT(*) FROM ts_daily_quotes"
        if where:
            query += " WHERE " + " AND ".join(where)
        return int(fetch_val(query, params) or 0)

    def latest_quote_date(self, *, ts_code: str) -> date | None:
        return self._latest_date("ts_daily_quotes", ts_code=ts_code)

    def latest_daily_basic_date(self, *, ts_code: str) -> date | None:
        return self._latest_date("ts_daily_basic", ts_code=ts_code)

    def latest_adj_factor_date(self, *, ts_code: str) -> date | None:
        return self._latest_date("ts_adj_factors", ts_code=ts_code)

    def latest_market_quote_date(self) -> date | None:
        value = fetch_val("SELECT MAX(trade_date) FROM ts_daily_quotes")
        return value if isinstance(value, date) else None

    def latest_synced_market_date(self) -> date | None:
        """Latest trade date the FULL-market daily sync completed (data_sync_progress status='OK').

        Authoritative full-market freshness criterion. Unlike ``latest_market_quote_date`` (MAX over
        ts_daily_quotes), a single on-demand row for one stock cannot prop this forward — it only
        advances when the whole-market ``daily`` sync marks a date OK. Returns None if no OK day yet
        (callers keep their own None handling; this deliberately does NOT fall back to MAX-any).
        """
        value = fetch_val(
            "SELECT MAX(trade_date) FROM data_sync_progress WHERE dataset = 'daily' AND status = 'OK'"
        )
        return value if isinstance(value, date) else None

    def _latest_date(self, table: str, *, ts_code: str) -> date | None:
        if table not in {"ts_daily_quotes", "ts_daily_basic", "ts_adj_factors"}:
            raise ValueError(f"unsupported timescale table: {table}")
        table = require_table(table)
        trade_date = require_column(table, "trade_date")
        value = fetch_val(f"SELECT MAX({trade_date}) FROM {table} WHERE ts_code = :ts_code", {"ts_code": ts_code.upper()})
        return value if isinstance(value, date) else None

    def _analysis_window_start(self, *, window_days: int, horizon_days: int = 0, lookback_days: int = 0) -> date:
        latest = self.latest_synced_market_date() or date.today()
        buffer_days = max(30, int(horizon_days) + int(lookback_days) + 10)
        return latest - timedelta(days=max(45, int(window_days) + buffer_days))

    _RECENT_WINDOW_BUFFER_DAYS = 60

    def _recent_start_date(self, limit: int) -> date:
        """VALUATION-CHUNK-PRUNING(2026-07-16):chunk 排除下界——无 trade_date 下界时规划器
        逐 chunk 评估 1304 个(1.61s 规划/99ms 执行);应用层算字面日期参传入后规划 117ms
        (隔离库实证)。★禁 SQL 内 `CURRENT_DATE - interval`:常量折叠不进 chunk 排除·
        仍 1.08s 规划。窗=2×limit+60 自然日(覆盖交易日率+节假日+常规停牌);窗内行数
        不足时调用方回退无界查询(新股/超长停牌)=结果严格等价。"""
        return date.today() - timedelta(days=int(limit) * 2 + self._RECENT_WINDOW_BUFFER_DAYS)

    def _fetch_recent_rows(self, sql_template: str, *, ts_code: str, limit: int) -> list[dict[str, Any]]:
        """窄窗优先 + 行数不足回退无界(等价保证)。sql_template 带 {bound} 占位。"""
        bounded = fetch_all(
            sql_template.format(bound=" AND trade_date >= :start_date"),
            {"ts_code": ts_code.upper(), "limit": int(limit), "start_date": self._recent_start_date(limit)},
        )
        if len(bounded) >= int(limit):
            return bounded
        return fetch_all(
            sql_template.format(bound=""),
            {"ts_code": ts_code.upper(), "limit": int(limit)},
        )

    def list_daily_quotes(self, *, ts_code: str, limit: int = 30) -> list[dict[str, Any]]:
        # 修复车C DF-1:读口过滤 NULL close(不动表数据)——下游指标/回测把 NULL 当 0 元价毒化全线
        return self._fetch_recent_rows(
            """
            SELECT ts_code, trade_date, open, high, low, close, pre_close,
                   pct_chg, vol, amount
            FROM ts_daily_quotes
            WHERE ts_code = :ts_code
              AND close IS NOT NULL{bound}
            ORDER BY trade_date DESC
            LIMIT :limit
            """,
            ts_code=ts_code,
            limit=limit,
        )

    def list_index_daily(self, *, ts_code: str, limit: int = 30) -> list[dict[str, Any]]:
        """⑳ 指数日线近 N 行(今日页 spark 用,latest-first);无 amount/复权列。"""
        return self._fetch_recent_rows(
            """
            SELECT ts_code, trade_date, open, high, low, close, volume, source
            FROM ts_index_daily
            WHERE ts_code = :ts_code{bound}
            ORDER BY trade_date DESC
            LIMIT :limit
            """,
            ts_code=ts_code,
            limit=limit,
        )

    def latest_daily_quote_by_codes(self, *, ts_codes: list[str]) -> dict[str, dict[str, Any]]:
        """批量版「每 code 最新 1 行日线」(消 per-code N+1;PM-3b 4-A)。

        UNNEST 输入集 + per-code LATERAL 复刻单查
        `WHERE ts_code=:c ORDER BY trade_date DESC LIMIT 1` 的语义。每个 code 独立回溯，
        因此停牌股不会被统一日期窗口截掉；无行的 code 不入 map。
        """
        codes = sorted({str(c).upper() for c in ts_codes if c})
        if not codes:
            return {}
        rows = fetch_all(
            """
            SELECT q.ts_code, q.trade_date, q.open, q.high, q.low, q.close, q.pre_close,
                   q.pct_chg, q.vol, q.amount
            FROM unnest(CAST(:codes AS text[])) AS requested(ts_code)
            JOIN LATERAL (
                SELECT daily.ts_code, daily.trade_date, daily.open, daily.high, daily.low, daily.close,
                       daily.pre_close, daily.pct_chg, daily.vol, daily.amount
                FROM ts_daily_quotes daily
                WHERE daily.ts_code = requested.ts_code
                ORDER BY daily.trade_date DESC
                LIMIT 1
            ) q ON TRUE
            """,
            {"codes": codes},
        )
        return {str(row["ts_code"]): row for row in rows if row.get("ts_code")}

    def list_daily_basic(self, *, ts_code: str, limit: int = 30) -> list[dict[str, Any]]:
        # VALUATION-CHUNK-PRUNING ①(:137 派工指名·估值链高频面)
        return self._fetch_recent_rows(
            """
            SELECT ts_code, trade_date, close, turnover_rate, turnover_rate_f,
                   volume_ratio, pe, pe_ttm, pb, ps, ps_ttm, dv_ratio,
                   dv_ttm, total_share, float_share, free_share,
                   total_mv, circ_mv
            FROM ts_daily_basic
            WHERE ts_code = :ts_code{bound}
            ORDER BY trade_date DESC
            LIMIT :limit
            """,
            ts_code=ts_code,
            limit=limit,
        )

    def list_adj_factors(self, *, ts_code: str, limit: int = 30) -> list[dict[str, Any]]:
        return self._fetch_recent_rows(
            """
            SELECT ts_code, trade_date, adj_factor
            FROM ts_adj_factors
            WHERE ts_code = :ts_code{bound}
            ORDER BY trade_date DESC
            LIMIT :limit
            """,
            ts_code=ts_code,
            limit=limit,
        )
