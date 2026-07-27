"""Per-account fixed-weight 净值回测(⑤ wire,A 型)。

以 as_of 的账户持仓权重(account_holdings_weights:市值权重、现金为余项)为**固定权重**,在 [start,end] 窗内
不调仓跑净值曲线,复用 research_portfolio 回测 helpers(_daily_closes / _portfolio_equity_curve /
_benchmark_curve / _equity_summary)。cash 分离已由 held(Σw≤1)+ _portfolio_equity_curve(cash_weight=1−Σw)
双重处理。空持仓 → 诚实空洞(available:false + note,不造曲线)。

输出适配前端 backtestSchema({metrics, equity, available} + passthrough):metrics(总/超额/年化收益、
最大回撤、年化波动、夏普)、equity(净值点)、benchmark(基准曲线)、coverage(by_code missing/partial)、
positions、provenance(数据起点/as_of/benchmark)、params。
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from src.repositories.timescale_store import TimescaleHistoricalStore
from src.services.account.account_attribution_service import account_holdings_weights
from src.services.research_portfolio.backtest import (
    _benchmark_curve,
    _daily_closes,
    _equity_summary,
    _portfolio_equity_curve,
)
from src.services.stock.stock_metadata_service import get_stock_metadata_map
from src.utils.dates import flexible_date_value as _date_value

_STORE = TimescaleHistoricalStore()
_DEFAULT_WINDOW_DAYS = 500  # ~250 交易日;无 start 时回看


def account_backtest_report(
    *,
    user_id: int,
    account_id: int,
    start_date: date | str | None = None,
    end_date: date | str | None = None,
    benchmark: str = "000300.SH",
    as_of: date | str | None = None,
) -> dict[str, Any]:
    decision = _date_value(as_of) if as_of else (_STORE.latest_synced_market_date() or date.today())
    if decision is None:
        return _empty("no synced market date", benchmark=benchmark, as_of=None)

    held = account_holdings_weights(user_id=user_id, account_id=account_id, as_of=decision)
    rows = _rows_from_holdings(held)
    if not rows:
        return _empty(f"no holdings as-of {decision.isoformat()}", benchmark=benchmark, as_of=decision)

    latest = _STORE.latest_synced_market_date() or date.today()
    end = _date_value(end_date) or latest
    start = _date_value(start_date) or (end - timedelta(days=_DEFAULT_WINDOW_DAYS))
    if end < start:
        return _empty("invalid date range", benchmark=benchmark, as_of=decision)

    ts_codes = [str(r["ts_code"]).upper() for r in rows]
    quote_rows = _daily_closes(ts_codes, start=start, end=end)
    curve, coverage = _portfolio_equity_curve(rows, quote_rows)
    if not curve:
        return _empty("no price data in window", benchmark=benchmark, as_of=decision)

    bench = _benchmark_curve(benchmark, start=start, end=end)
    summary = _equity_summary(curve)
    bench_total = (bench.get("summary") or {}).get("total_return")
    if bench_total is not None:
        summary["benchmark_return"] = bench_total
        summary["excess_return"] = (summary.get("total_return") or 0.0) - (bench_total or 0.0)

    return adapt_account_backtest(
        summary=summary, curve=curve, bench=bench, coverage=coverage, rows=rows,
        as_of=decision, start=start, end=end, benchmark=benchmark,
    )


def _rows_from_holdings(held: dict[str, float]) -> list[dict[str, Any]]:
    codes = [str(c).upper() for c, w in (held or {}).items() if _to_float(w) > 0]
    if not codes:
        return []
    names = get_stock_metadata_map(codes)
    return [
        {"ts_code": c, "stock_name": (names.get(c) or {}).get("name"), "target_weight": _to_float(held[orig])}
        for orig, c in ((o, str(o).upper()) for o in held)
        if _to_float(held[orig]) > 0
    ]


# --------------------------------------------------------------------------- #
# adapter: helper 输出 → 前端 backtestSchema({metrics, equity, available} + passthrough)
# --------------------------------------------------------------------------- #
def adapt_account_backtest(
    *,
    summary: dict[str, Any],
    curve: list[dict[str, Any]],
    bench: dict[str, Any],
    coverage: dict[str, Any],
    rows: list[dict[str, Any]],
    as_of: date,
    start: date,
    end: date,
    benchmark: str,
) -> dict[str, Any]:
    stock_weight = sum(_to_float(r.get("target_weight")) for r in rows)
    by_code = coverage.get("by_code") or {}
    return {
        "available": True,
        "metrics": _metrics(summary),
        "equity": [{"date": p["date"], "value": p.get("equity")} for p in curve],
        "benchmark": {
            "ts_code": bench.get("ts_code"),
            "equity": [{"date": p["date"], "value": p.get("equity")} for p in (bench.get("equity_curve") or [])],
            "summary": bench.get("summary"),
        },
        "summary": summary,
        "coverage": {"status": coverage.get("status"), "missing_count": coverage.get("missing_count", 0),
                     "missing_codes": coverage.get("missing_codes", []), "by_code": by_code},
        "positions": [
            {
                "ts_code": r["ts_code"],
                "stock_name": r.get("stock_name"),
                "weight": round(_to_float(r.get("target_weight")), 6),
                "data_points": (by_code.get(str(r["ts_code"]).upper()) or {}).get("data_points", 0),
                "status": (by_code.get(str(r["ts_code"]).upper()) or {}).get("status", "missing"),
            }
            for r in rows
        ],
        "cash_weight": round(max(0.0, 1.0 - stock_weight), 6),  # 现金余项(固定权重、不调仓)
        "provenance": {
            "data_start": curve[0]["date"] if curve else None,  # 实际数据起点(可能晚于请求 start)
            "data_end": curve[-1]["date"] if curve else None,
            "as_of": as_of.isoformat(),
            "benchmark": benchmark,
        },
        "params": {"start": start.isoformat(), "end": end.isoformat(), "benchmark": benchmark, "as_of": as_of.isoformat()},
        "note": "固定权重净值回测(以 as_of 持仓权重、窗内不调仓);现金按余项计、不计收益。",
    }


def _metrics(summary: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def add(key: str, label: str, value: Any, unit: str) -> None:
        if value is not None:
            out.append({"key": key, "label": label, "value": round(float(value), 4), "unit": unit})

    add("total_return", "总收益", _pct(summary.get("total_return")), "%")
    add("excess_return", "超额收益", _pct(summary.get("excess_return")), "%")
    add("annual_return", "年化收益", _pct(summary.get("annual_return")), "%")
    add("max_drawdown", "最大回撤", _pct(summary.get("max_drawdown")), "%")
    add("volatility", "年化波动", _pct(summary.get("volatility")), "%")
    add("sharpe", "夏普", summary.get("sharpe"), "")
    add("benchmark_return", "基准收益", _pct(summary.get("benchmark_return")), "%")
    return out


def _empty(reason: str, *, benchmark: str, as_of: date | None) -> dict[str, Any]:
    """DE-FAB 诚实空洞 — 不造净值/指标。"""
    as_of_iso = as_of.isoformat() if as_of else None
    return {
        "available": False,
        "metrics": [],
        "equity": [],
        "benchmark": {"ts_code": benchmark, "equity": [], "summary": None},
        "summary": None,
        "coverage": {"status": "no_data", "missing_count": 0, "missing_codes": [], "by_code": {}},
        "positions": [],
        "cash_weight": None,
        "provenance": {"data_start": None, "data_end": None, "as_of": as_of_iso, "benchmark": benchmark},
        "params": {"benchmark": benchmark, "as_of": as_of_iso},
        "note": f"回测不可用:{reason}",
    }


def _pct(value: Any) -> float | None:
    if value is None:
        return None
    return float(value) * 100.0


def _to_float(value: Any) -> float:
    if value is None:
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0
