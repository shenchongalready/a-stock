from __future__ import annotations

from src.services.research_portfolio.common import *  # noqa: F403
from src.services.research_portfolio.comparison import _normalize_target_rows, _portfolio_constraints
from src.services.research_portfolio.queries import get_research_portfolio
from src.services.market.index_daily_service import is_index_code  # ⑳ benchmark 指数分流到 ts_index_daily

def backtest_research_portfolio(
    user_id: int,
    portfolio_id: int,
    *,
    start: date | None = None,
    end: date | None = None,
    days: int = 250,
) -> dict[str, Any]:
    portfolio = get_research_portfolio(user_id, portfolio_id)
    rows = [
        {
            "ts_code": row["ts_code"],
            "stock_name": row.get("stock_name"),
            "target_weight": _decimal(row.get("target_weight")),
            "raw_target_weight": _decimal(row.get("target_weight")),
        }
        for row in portfolio.get("positions") or []
        if _decimal(row.get("target_weight")) > 0
    ]
    constraints = _portfolio_constraints(portfolio)
    normalization = _normalize_target_rows(rows, constraints)
    latest = _TIMESCALE_STORE.latest_synced_market_date() or date.today()
    end_date = end or latest
    start_date = start or (end_date - timedelta(days=max(30, int(days) * 2)))
    ts_codes = [str(row["ts_code"]).upper() for row in rows]
    quote_rows = _daily_closes(ts_codes, start=start_date, end=end_date)
    curve, coverage = _portfolio_equity_curve(rows, quote_rows)
    benchmark = _benchmark_curve(portfolio.get("benchmark"), start=start_date, end=end_date)
    summary = _equity_summary(curve)
    if benchmark.get("summary"):
        summary["benchmark_return"] = benchmark["summary"].get("total_return")
        summary["excess_return"] = summary.get("total_return", 0.0) - (benchmark["summary"].get("total_return") or 0.0)
    return {
        "portfolio": portfolio,
        "params": {
            "start": start_date.isoformat(),
            "end": end_date.isoformat(),
            "days": days,
            "benchmark": portfolio.get("benchmark"),
        },
        "summary": {
            **summary,
            "position_count": len(rows),
            "target_weight_sum": sum((_decimal(row["target_weight"]) for row in rows), ZERO),
            "raw_target_weight_sum": normalization["raw_target_weight_sum"],
            "expected_weight_sum": normalization["expected_weight_sum"],
            "target_weights_normalized": normalization["normalized"],
            "cash_weight": max(ZERO, Decimal("1") - sum((_decimal(row["target_weight"]) for row in rows), ZERO)),
            "coverage": coverage,
        },
        "equity_curve": curve,
        "benchmark": benchmark,
        "positions": [
            {
                "ts_code": row["ts_code"],
                "stock_name": row.get("stock_name"),
                "target_weight": row["target_weight"],
                "data_points": coverage["by_code"].get(row["ts_code"], {}).get("data_points", 0),
                "status": coverage["by_code"].get(row["ts_code"], {}).get("status", "missing"),
            }
            for row in rows
        ],
    }

def _daily_closes(ts_codes: list[str], *, start: date, end: date) -> dict[str, list[dict[str, Any]]]:
    if not ts_codes:
        return {}
    codes = [code.upper() for code in ts_codes]
    # ⑳ 指数码走 ts_index_daily(腾讯)、个股仍 ts_daily_quotes(Tushare);两路合并、跨源 close 均可比(归一后相对曲线)。
    index_codes = [c for c in codes if is_index_code(c)]
    stock_codes = [c for c in codes if not is_index_code(c)]
    out: dict[str, list[dict[str, Any]]] = {}

    def _collect(rows: list[dict[str, Any]]) -> None:
        for row in rows:
            out.setdefault(str(row["ts_code"]), []).append(dict(row))

    if stock_codes:
        _collect(
            fetch_all(
                """
                SELECT ts_code, trade_date, close, pct_chg
                FROM ts_daily_quotes
                WHERE ts_code = ANY(:ts_codes)
                  AND trade_date >= :start
                  AND trade_date <= :end
                  AND close IS NOT NULL
                ORDER BY ts_code, trade_date
                """,
                {"ts_codes": stock_codes, "start": start, "end": end},
            )
        )
    if index_codes:
        _collect(
            fetch_all(
                """
                SELECT ts_code, trade_date, close
                FROM ts_index_daily
                WHERE ts_code = ANY(:ts_codes)
                  AND trade_date >= :start
                  AND trade_date <= :end
                  AND close IS NOT NULL
                ORDER BY ts_code, trade_date
                """,
                {"ts_codes": index_codes, "start": start, "end": end},
            )
        )
    return out

def _portfolio_equity_curve(
    positions: list[dict[str, Any]],
    quote_rows: dict[str, list[dict[str, Any]]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    positive_positions = [row for row in positions if _decimal(row.get("target_weight")) > 0]
    by_code: dict[str, dict[date, dict[str, Any]]] = {}
    coverage_by_code: dict[str, dict[str, Any]] = {}
    for position in positive_positions:
        code = str(position["ts_code"]).upper()
        rows = quote_rows.get(code) or []
        by_code[code] = {row["trade_date"]: row for row in rows if _decimal(row.get("close")) > 0}
        coverage_by_code[code] = {
            "data_points": len(by_code[code]),
            "status": "ready" if by_code[code] else "missing",
        }
    missing = [code for code, item in coverage_by_code.items() if item["status"] == "missing"]

    def _coverage(status: str) -> dict[str, Any]:
        return {
            "status": status,
            "by_code": coverage_by_code,
            "missing_count": len(missing),
            "missing_codes": missing[:20],
        }

    if not positive_positions:
        return [], _coverage("no_data")
    if missing:
        return [], _coverage("no_data")

    first_date = {code: min(rows) for code, rows in by_code.items()}
    last_date = {code: max(rows) for code, rows in by_code.items()}
    common_start = max(first_date.values())
    # 至少要存在一个各标的有效日期区间共同覆盖的时点；完全错开的样本不能靠跨区间
    # forward-fill 拼成貌似完整的组合。
    if common_start > min(last_date.values()):
        earliest_start = min(first_date.values())
        for code in coverage_by_code:
            if first_date[code] > earliest_start:
                coverage_by_code[code]["status"] = "partial"
        return [], _coverage("no_data")

    dates = sorted({trade_date for rows in by_code.values() for trade_date in rows if trade_date >= common_start})
    if not dates:
        return [], _coverage("no_data")

    earliest_start = min(first_date.values())
    for code, item in coverage_by_code.items():
        missing_after_start = any(trade_date not in by_code[code] for trade_date in dates)
        if first_date[code] > earliest_start or missing_after_start:
            item["status"] = "partial"

    # FA3-BT-1(公式科学性维修复车F·2026-07-11):每股相对净值改复权收益链——原 current/base 两点
    # raw close 比跨除权把断层算收益(高分红/送转股假回撤·MDD 虚大)。行有 pct_chg(已证=复权日
    # 收益·P-8)用 (1+pct/100) 累乘;缺(指数行无此列/NULL)回落 raw 环比(不臆造·指数无除权=等价)。
    rel_value = {code: Decimal("1") for code in by_code}
    prev_close = {
        code: _decimal(rows[max(day for day in rows if day <= common_start)].get("close"))
        for code, rows in by_code.items()
    }
    equity_curve: list[dict[str, Any]] = []
    stock_weight_sum = sum((_decimal(row.get("target_weight")) for row in positive_positions), ZERO)
    cash_weight = max(ZERO, Decimal("1") - stock_weight_sum)
    initial_value = cash_weight + stock_weight_sum
    for trade_date in dates:
        stock_value = ZERO
        for position in positive_positions:
            code = str(position["ts_code"]).upper()
            row = by_code.get(code, {}).get(trade_date)
            # 共同起点是全体标的归一化基准，首日一律为 1.0；不得把某标的在该日
            # 首次出现时携带的 pct_chg 当成组合首日收益。
            if trade_date != common_start and row is not None:
                close = _decimal(row.get("close"))
                pct = row.get("pct_chg")
                if pct is not None:
                    rel_value[code] *= Decimal("1") + _decimal(pct) / Decimal("100")
                elif prev_close.get(code):
                    rel_value[code] *= close / prev_close[code]
                prev_close[code] = close
            elif row is not None:
                # 共同起点可能没有较早标的的当日 bar；有则刷新 fallback close，无则沿用
                # 起点前最后有效 close。rel_value 始终保持 1.0。
                prev_close[code] = _decimal(row.get("close"))
            weight = _decimal(position.get("target_weight"))
            stock_value += weight * rel_value[code]
        equity = (cash_weight + stock_value) / initial_value if initial_value else ZERO
        equity_curve.append(
            {
                "date": trade_date.isoformat(),
                "equity": float(equity),
                "daily_return": 0.0,
                "active_weight": float(stock_weight_sum),
            }
        )
    for index in range(1, len(equity_curve)):
        prev = float(equity_curve[index - 1]["equity"])
        curr = float(equity_curve[index]["equity"])
        equity_curve[index]["daily_return"] = curr / prev - 1 if prev else 0.0
    partial = any(item["status"] != "ready" for item in coverage_by_code.values())
    return equity_curve, _coverage("partial" if partial else "ready")

def _benchmark_curve(benchmark: Any, *, start: date, end: date) -> dict[str, Any]:
    code = str(benchmark or "").strip().upper()
    if not code:
        return {"ts_code": None, "summary": None, "equity_curve": []}
    quotes = _daily_closes([code], start=start, end=end).get(code) or []
    if not quotes:
        return {"ts_code": code, "summary": {"note": "benchmark data unavailable"}, "equity_curve": []}
    base = _decimal(quotes[0].get("close"))
    curve = [
        {
            "date": row["trade_date"].isoformat(),
            "equity": float(_decimal(row.get("close")) / base) if base else 1.0,
        }
        for row in quotes
    ]
    return {"ts_code": code, "summary": _equity_summary(curve), "equity_curve": curve}

def _equity_summary(curve: list[dict[str, Any]]) -> dict[str, Any]:
    if not curve:
        return {
            "samples": 0,
            "total_return": 0.0,
            "annual_return": 0.0,
            "max_drawdown": 0.0,
            "volatility": 0.0,
            "sharpe": 0.0,
        }
    equities = [float(row["equity"]) for row in curve]
    # 修复车C DF-2:基准曲线行只有 date/equity 两键——缺 daily_return 时 or 0.0 会让收益序列恒全 0,
    # vol/sharpe 恒 0 冒充实算统计量与真实 total_return 并排;缺键改从 equity 序列现算(同口径派生),
    # 组合曲线自带 daily_return(producer :160/:167)走原路径不变
    if any(row.get("daily_return") is not None for row in curve[1:]):
        returns = [float(row.get("daily_return") or 0.0) for row in curve[1:]]
    else:
        returns = [equities[i] / equities[i - 1] - 1 for i in range(1, len(equities)) if equities[i - 1]]
    total_return = equities[-1] / equities[0] - 1 if equities[0] else 0.0
    samples = len(equities)
    annual_return = (1 + total_return) ** (250 / max(samples, 1)) - 1
    peak = equities[0]
    max_drawdown = 0.0
    for value in equities:
        peak = max(peak, value)
        max_drawdown = min(max_drawdown, value / peak - 1 if peak else 0.0)
    volatility = pstdev(returns) * sqrt(250) if len(returns) > 1 else 0.0
    sharpe = (mean(returns) / pstdev(returns) * sqrt(250)) if len(returns) > 1 and pstdev(returns) > 1e-9 else 0.0
    return {
        "start_date": curve[0]["date"],
        "end_date": curve[-1]["date"],
        "samples": samples,
        "total_return": total_return,
        "annual_return": annual_return,
        "max_drawdown": max_drawdown,
        "volatility": volatility,
        "sharpe": sharpe,
        "final_equity": equities[-1],
    }

__all__ = ['backtest_research_portfolio', '_daily_closes', '_portfolio_equity_curve', '_benchmark_curve', '_equity_summary']
