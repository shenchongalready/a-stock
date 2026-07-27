"""③-2 批量预取:load_stock_contexts_batch(codes) 一次拉全 universe,内存切片成与 _load_stock_context
(context.py:11)逐字等价的 per-stock ctx,消 per-stock 9 查询 × N 的 N+1。

每条批量查询复刻对应单股查询的 列/ORDER/LIMIT/dedup:
  - daily_quotes/daily_basic/adj_factors(timescale_historical_market_mixin.py:89/124/139):
    UNNEST 输入集 + per-code LATERAL `WHERE ts_code=:c ORDER BY trade_date DESC LIMIT n`。
  - fundamentals(fundamental_store._list_rows:210,PIT as-of 路径):DISTINCT ON(end_date) vintage +
    ORDER end_date DESC,ann_date DESC,update_flag DESC,report_type DESC → DISTINCT ON(ts_code,end_date)
    + ROW_NUMBER() OVER(PARTITION BY ts_code ORDER BY end_date DESC) <= n。
  - event_impacts(event_query/impacts.py:24):impact_rows(JOIN)+src CTE → ROW_NUMBER per ts_code。
  - stock_metadata:复用既有批量 get_stock_metadata_map。
qfq 复用 price_adjustment.adjust_quotes_from_rows(纯内存,与单股 load_adjusted_quotes 等价)。
真库 byte 等价靠 Codex 差分台终证(沙箱无真库);此处证切片/装配逻辑。
"""
from __future__ import annotations

from datetime import date
from typing import Any

from src.infrastructure.postgres import fetch_all
from src.services.event_query.common import _source_priority_case
from src.services.market.price_adjustment_service import adjust_quotes_from_rows
from src.services.stock.stock_metadata_service import get_stock_metadata_map

_DAILY_QUOTE_LIMIT = 260
_ADJ_FACTOR_LIMIT = 260
_DAILY_BASIC_LIMIT = 1
_FINANCIAL_LIMIT = 9
_STATEMENT_LIMIT = 9
_EVENT_IMPACT_LIMIT = 10

# fundamental 表白名单(= FundamentalStore._TABLES;批量 SQL 动态表名,仅这 4 个字面量、非用户输入)
_FUND_TABLES = ("financial_indicators", "income_statements", "balance_sheets", "cashflow_statements")


def _norm_codes(codes: list[str]) -> list[str]:
    return sorted({str(c).upper() for c in codes if c})


def _group_by_code(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        out.setdefault(str(row.get("ts_code")), []).append(row)
    return out


# DP-P0-1 ②(2026-07-17):有界 LATERAL——无 trade_date 下界时 Timescale 规划器对 hypertable
# DESC 扫逐 chunk 评估(daily latest 规划 1-1.9s/adj 0.7-1.3s·B-P1-2 同族);字面日期下界参
# 进 chunk 排除(★禁 SQL 内 CURRENT_DATE 算·常量折叠不进排除)。窗=2×limit+60 自然日
# (交易日率+节假日+常规停牌);★等价护栏(③-2 单股 byte 等价不破):窗内行数 < limit 的
# code 按 code 集回退无界重查(新股/超长停牌)=结果严格等价(非概率等价)。
_RECENT_WINDOW_BUFFER_DAYS = 60


def _recent_start_date(limit: int) -> Any:
    from datetime import date, timedelta

    return date.today() - timedelta(days=int(limit) * 2 + _RECENT_WINDOW_BUFFER_DAYS)


def _bounded_lateral_fetch(sql_template: str, codes: list[str], limit: int) -> dict[str, list[dict[str, Any]]]:
    """sql_template 带 {bound} 占位(LATERAL 内)。窄窗优先;短缺 code 集回退无界(等价保证)。"""
    bounded = fetch_all(
        sql_template.format(bound=" AND daily.trade_date >= :start_date"),
        {"codes": codes, "limit": int(limit), "start_date": _recent_start_date(limit)},
    )
    grouped = _group_by_code(bounded)
    short_codes = [c for c in codes if len(grouped.get(c, [])) < int(limit)]
    if short_codes:
        refetched = fetch_all(
            sql_template.format(bound=""),
            {"codes": short_codes, "limit": int(limit)},
        )
        grouped.update(_group_by_code(refetched))
    return grouped


def _batch_daily_quotes(codes: list[str]) -> dict[str, list[dict[str, Any]]]:
    return _bounded_lateral_fetch(
        """
        SELECT q.ts_code, q.trade_date, q.open, q.high, q.low, q.close, q.pre_close,
               q.pct_chg, q.vol, q.amount
        FROM unnest(CAST(:codes AS text[])) AS requested(ts_code)
        JOIN LATERAL (
            SELECT daily.ts_code, daily.trade_date, daily.open, daily.high, daily.low, daily.close,
                   daily.pre_close, daily.pct_chg, daily.vol, daily.amount
            FROM ts_daily_quotes daily
            WHERE daily.ts_code = requested.ts_code{bound}
            ORDER BY daily.trade_date DESC
            LIMIT :limit
        ) q ON TRUE
        ORDER BY q.ts_code, q.trade_date DESC
        """,
        codes,
        _DAILY_QUOTE_LIMIT,
    )


def _batch_daily_basic(codes: list[str]) -> dict[str, list[dict[str, Any]]]:
    return _bounded_lateral_fetch(
        """
        SELECT b.ts_code, b.trade_date, b.close, b.turnover_rate, b.turnover_rate_f, b.volume_ratio,
               b.pe, b.pe_ttm, b.pb, b.ps, b.ps_ttm, b.dv_ratio, b.dv_ttm, b.total_share,
               b.float_share, b.free_share, b.total_mv, b.circ_mv
        FROM unnest(CAST(:codes AS text[])) AS requested(ts_code)
        JOIN LATERAL (
            SELECT daily.ts_code, daily.trade_date, daily.close, daily.turnover_rate,
                   daily.turnover_rate_f, daily.volume_ratio, daily.pe, daily.pe_ttm, daily.pb,
                   daily.ps, daily.ps_ttm, daily.dv_ratio, daily.dv_ttm, daily.total_share,
                   daily.float_share, daily.free_share, daily.total_mv, daily.circ_mv
            FROM ts_daily_basic daily
            WHERE daily.ts_code = requested.ts_code{bound}
            ORDER BY daily.trade_date DESC
            LIMIT :limit
        ) b ON TRUE
        ORDER BY b.ts_code, b.trade_date DESC
        """,
        codes,
        _DAILY_BASIC_LIMIT,
    )


def _batch_adj_factors(codes: list[str]) -> dict[str, list[dict[str, Any]]]:
    return _bounded_lateral_fetch(
        """
        SELECT a.ts_code, a.trade_date, a.adj_factor
        FROM unnest(CAST(:codes AS text[])) AS requested(ts_code)
        JOIN LATERAL (
            SELECT daily.ts_code, daily.trade_date, daily.adj_factor
            FROM ts_adj_factors daily
            WHERE daily.ts_code = requested.ts_code{bound}
            ORDER BY daily.trade_date DESC
            LIMIT :limit
        ) a ON TRUE
        ORDER BY a.ts_code, a.trade_date DESC
        """,
        codes,
        _ADJ_FACTOR_LIMIT,
    )


def _batch_fundamentals(
    codes: list[str],
    table: str,
    limit: int,
    *,
    as_of_date: date,
) -> dict[str, list[dict[str, Any]]]:
    if table not in _FUND_TABLES:
        raise ValueError(f"unsupported fundamental table: {table}")
    rows = fetch_all(
        f"""
        WITH vintage AS (
            SELECT DISTINCT ON (ts_code, end_date) *
            FROM {table}
            WHERE ts_code = ANY(:codes)
              AND ann_date IS NOT NULL
              AND ann_date <= :as_of_date
            ORDER BY ts_code, end_date DESC, ann_date DESC,
                     COALESCE(update_flag, '') DESC, COALESCE(report_type, '') DESC
        ),
        ranked AS (
            SELECT *, ROW_NUMBER() OVER (PARTITION BY ts_code ORDER BY end_date DESC) AS _rn
            FROM vintage
        )
        SELECT * FROM ranked WHERE _rn <= :limit ORDER BY ts_code, end_date DESC
        """,
        {"codes": codes, "limit": int(limit), "as_of_date": as_of_date},
    )
    for row in rows:
        row.pop("_rn", None)
    return _group_by_code(rows)


def _batch_event_impacts(codes: list[str]) -> dict[str, list[dict[str, Any]]]:
    source_priority_sql = _source_priority_case("l")
    rows = fetch_all(
        f"""
        WITH impact_rows AS (
            SELECT i.*, e.event_title, e.event_summary, e.event_type, e.polarity, e.event_time,
                   ROW_NUMBER() OVER (PARTITION BY i.ts_code ORDER BY COALESCE(i.final_confidence, 0) DESC, i.id DESC) AS _rn
            FROM event_stock_impacts i
            JOIN event_records e ON e.event_id = i.event_id
            WHERE i.ts_code = ANY(:codes)
        ),
        selected AS (
            SELECT * FROM impact_rows WHERE _rn <= :limit
        ),
        src AS (
            SELECT l.event_id,
                   string_agg(DISTINCT CAST(l.source AS VARCHAR), ',') AS sources,
                   MAX({source_priority_sql}) AS source_priority
            FROM event_source_links l
            JOIN (SELECT DISTINCT event_id FROM selected) sel ON sel.event_id = l.event_id
            GROUP BY l.event_id
        )
        SELECT s.*, src.sources, src.source_priority
        FROM selected s
        LEFT JOIN src ON src.event_id = s.event_id
        ORDER BY s.ts_code, COALESCE(s.final_confidence, 0) DESC, s.id DESC
        """,
        {"codes": codes, "limit": _EVENT_IMPACT_LIMIT},
    )
    for row in rows:
        row.pop("_rn", None)
    return _group_by_code(rows)


def load_stock_contexts_batch(
    codes: list[str],
    *,
    as_of_date: date | None = None,
) -> dict[str, dict[str, Any]]:
    """全 universe 一次预取 → {ts_code: ctx},ctx 与 _load_stock_context(ts_code) 逐字等价。"""
    norm = _norm_codes(codes)
    if not norm:
        return {}
    if as_of_date is None:
        # Lazy import avoids a module-load cycle while keeping one canonical
        # Shanghai date helper for the single and batch paths.
        from src.services.factor.factor_parts.context import _shanghai_fundamental_date

        as_of_date = _shanghai_fundamental_date()
    metadata = get_stock_metadata_map(norm)
    quotes = _batch_daily_quotes(norm)
    basics = _batch_daily_basic(norm)
    adj = _batch_adj_factors(norm)
    financial = _batch_fundamentals(
        norm,
        "financial_indicators",
        _FINANCIAL_LIMIT,
        as_of_date=as_of_date,
    )
    incomes = _batch_fundamentals(
        norm,
        "income_statements",
        _STATEMENT_LIMIT,
        as_of_date=as_of_date,
    )
    balances = _batch_fundamentals(
        norm,
        "balance_sheets",
        _STATEMENT_LIMIT,
        as_of_date=as_of_date,
    )
    cashflows = _batch_fundamentals(
        norm,
        "cashflow_statements",
        _STATEMENT_LIMIT,
        as_of_date=as_of_date,
    )
    events = _batch_event_impacts(norm)

    out: dict[str, dict[str, Any]] = {}
    for code in norm:
        raw_quotes = quotes.get(code, [])  # DESC, ≤260
        adjusted = adjust_quotes_from_rows(code, quote_rows=raw_quotes, factor_rows=adj.get(code, []), mode="qfq")
        basic_rows = basics.get(code, [])
        fin_rows = financial.get(code, [])
        out[code] = {
            "basic": metadata.get(code, {}) or {},
            "daily_basic": basic_rows[0] if basic_rows else {},
            "quotes": adjusted.get("rows") or list(reversed(raw_quotes)),
            "price_adjustment": adjusted,
            "financial": fin_rows[0] if fin_rows else {},
            "incomes": incomes.get(code, []),
            "balances": balances.get(code, []),
            "cashflows": cashflows.get(code, []),
            "recent_impacts": events.get(code, []),
            "_fundamental_as_of_date": as_of_date,
        }
    return out
