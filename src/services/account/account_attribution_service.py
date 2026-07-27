"""Per-account factor-attribution report (validate-before-build ruled, A-型).

Wires the working PIT engine ``build_attribution_report`` (PA-5-5) to a per-account report — the
old attribution endpoint was a deprecated route pruned in DM-3 Phase 2; the engine was never wired.

holdings_by_date is built by replaying ``account_trades`` as-of each month-end trading day
(``research_portfolio_positions`` is a current-only target_weight snapshot, NOT a time series).
Weight口径 (architect-ruled): ``weight = quantity × close@D / total_assets`` where total_assets =
stock market value + cash; the per-stock weights sum to ≤1 and cash is the un-attributed remainder
— which matches the engine NOT normalizing holdings (only the benchmark is normalized). close@D is
the same-day close, falling back to the latest close ≤ D for a suspended stock (DE-FAB: market value
is the last real price, never zeroed); a holding with no close at all is skipped.

The engine's multi-period ``linked_attribution`` is adapted to the frontend ``attributionSchema``
(factors[]/specific_return/total_excess/residual/window/available/note). Numbers are × 100 (engine
decimals → frontend percent). t_stat is null (the linking does not produce it — DE-FAB, not invented).
Missing holdings / risk-model / specific-returns data → ``available: false`` (honest empty-state).
"""
from __future__ import annotations

from bisect import bisect_right
from datetime import date, timedelta
from typing import Any

from src.infrastructure.postgres import fetch_all
from src.quant.attribution.pit import build_attribution_report
from src.repositories.risk_model_repository_parts.factor_returns import (
    AttributionMarketReturnsUnavailable,
)
from src.services.account.account_workspace_service import (
    list_cash_flows,
    list_trades,
    replay_account_positions,
)
from src.services.account.accounting import signed_cash_flow_amount
from src.utils.dates import flexible_date_value as _date_value

def account_attribution_report(
    *,
    user_id: int,
    account_id: int,
    start_date: date | str,
    end_date: date | str,
    benchmark_index_code: str = "000300.SH",
) -> dict[str, Any]:
    return compute_account_attribution_canonical(
        user_id=user_id,
        account_id=account_id,
        start_date=start_date,
        end_date=end_date,
        benchmark_index_code=benchmark_index_code,
    )["public"]


def compute_account_attribution_canonical(
    *,
    user_id: int,
    account_id: int,
    start_date: date | str,
    end_date: date | str,
    benchmark_index_code: str = "000300.SH",
    raise_unexpected: bool = False,
) -> dict[str, Any]:
    """Return the existing public adapter plus its exact internal engine result.

    The ordinary synchronous GET calls this function through
    :func:`account_attribution_report` and still returns only ``public``.  The
    Phase-A snapshot worker is the sole consumer of ``internal``.
    """

    # default window = the trailing ~12 months (→ ~12 monthly periods) when unspecified
    end = _date_value(end_date) or date.today()
    start = _date_value(start_date) or (end - timedelta(days=365))
    if end < start:
        return _canonical_empty("invalid date range", "invalid_date_range")

    trades = list_trades(user_id, account_id)
    cash_flows = list_cash_flows(user_id, account_id)
    boundaries = _month_end_trading_days(start, end)
    if not boundaries:
        return _canonical_empty(
            "no month-end trading days in range",
            "no_month_end_trading_days",
        )

    holdings_by_date = _build_holdings_by_date(trades, cash_flows, boundaries)
    if not holdings_by_date:
        return _canonical_empty("no holdings in window", "no_holdings")

    try:
        report = build_attribution_report(
            start_date=start,
            end_date=end,
            holdings_by_date=holdings_by_date,
            benchmark_index_code=benchmark_index_code,
        )
    except AttributionMarketReturnsUnavailable:
        return _canonical_empty(
            "attribution market returns unavailable",
            "market_returns_unavailable",
        )
    except Exception as exc:  # noqa: BLE001 — risk-model/specific-returns data missing → honest empty
        if raise_unexpected:
            raise
        return _canonical_empty(
            f"attribution engine: {str(exc)[:160]}",
            "attribution_engine_unavailable",
        )
    metadata = report.get("metadata") or {}
    total_periods = max(int(metadata.get("period_count") or len(report.get("periods") or [])), 0)
    complete_periods = max(int(metadata.get("complete_period_count") or 0), 0)
    complete_periods = min(complete_periods, total_periods)
    return {
        "internal": report,
        "public": adapt_attribution_report(report, start=start, end=end),
        "coverage": {
            "complete_periods": complete_periods,
            "total_periods": total_periods,
            "missing_periods": total_periods - complete_periods,
        },
    }


def _canonical_empty(reason: str, reason_code: str) -> dict[str, Any]:
    return {
        "internal": {"status": "unavailable", "reason_code": reason_code},
        "public": _empty(reason),
        "coverage": {
            "complete_periods": 0,
            "total_periods": 0,
            "missing_periods": 0,
        },
    }


# --------------------------------------------------------------------------- #
# holdings: replay as-of each boundary → market-value weights
# --------------------------------------------------------------------------- #
def account_holdings_weights(*, user_id: int, account_id: int, as_of: date) -> dict[str, float]:
    """Current market-value weights for an account as-of a date (reused by the rebalance service).

    Same口径 as the attribution holdings: replay account_trades ≤ as_of → positions × close@as_of /
    total_assets (stock MV + cash); per-stock weights sum ≤1, cash is the un-attributed remainder.
    """
    return account_holdings_allocation(user_id=user_id, account_id=account_id, as_of=as_of)["weights"]


def account_holdings_allocation(*, user_id: int, account_id: int, as_of: date) -> dict[str, Any]:
    """Return account weights and the same as-of total-assets denominator in CNY."""

    trades = list_trades(user_id, account_id)
    cash_flows = list_cash_flows(user_id, account_id)
    return _build_holdings_state_by_date(trades, cash_flows, [as_of]).get(
        as_of,
        {"weights": {}, "total_assets": None},
    )


def _build_holdings_by_date(
    trades: list[dict[str, Any]],
    cash_flows: list[dict[str, Any]],
    boundaries: list[date],
) -> dict[date, dict[str, float]]:
    states = _build_holdings_state_by_date(trades, cash_flows, boundaries)
    return {day: dict(state["weights"]) for day, state in states.items() if state.get("weights")}


def _build_holdings_state_by_date(
    trades: list[dict[str, Any]],
    cash_flows: list[dict[str, Any]],
    boundaries: list[date],
) -> dict[date, dict[str, Any]]:
    # perf 修车 F9:两遍式——先重放各边界持仓集码,一次批量取全边界收盘(原 per-boundary
    # 循环查询 = 月度边界 N+1),再逐边界组权重
    per_boundary: dict[date, tuple[list[dict[str, Any]], dict[str, Any]]] = {}
    all_codes: set[str] = set()
    for d in boundaries:
        as_of = _trades_on_or_before(trades, d)
        positions = replay_account_positions(as_of)
        codes = [code for code, pos in positions.items() if _to_float(pos.get("quantity")) > 0]
        per_boundary[d] = (as_of, positions)
        all_codes.update(str(c).upper() for c in codes)
    closes_by_boundary = _closes_for_boundaries(sorted(all_codes), sorted(per_boundary))

    holdings: dict[date, dict[str, Any]] = {}
    for d, (as_of, positions) in per_boundary.items():
        codes = [code for code, pos in positions.items() if _to_float(pos.get("quantity")) > 0]
        closes = closes_by_boundary.get(d, {})
        stock_mv = sum(_to_float(positions[c]["quantity"]) * closes[c] for c in codes if c in closes)
        cash = _cash_as_of(cash_flows, as_of, d)
        total_assets = stock_mv + cash
        if total_assets <= 0:
            continue
        weights = {
            c: (_to_float(positions[c]["quantity"]) * closes[c]) / total_assets
            for c in codes
            if c in closes  # no close within lookback → skip (not zeroed into the denominator)
        }
        holdings[d] = {"weights": weights, "total_assets": float(total_assets)}
    return holdings


def _trades_on_or_before(trades: list[dict[str, Any]], d: date) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for trade in trades:
        td = _date_value(trade.get("trade_date"))
        if td is not None and td <= d:
            out.append(trade)
    return out


def _cash_as_of(cash_flows: list[dict[str, Any]], trades_as_of: list[dict[str, Any]], d: date) -> float:
    """cash@D = Σ cash-flows ≤ D (withdrawals negative) + Σ trade cash deltas ≤ D."""
    cash = 0.0
    for flow in cash_flows:
        fd = _date_value(flow.get("flow_date"))
        if fd is None or fd > d:
            continue
        cash += float(signed_cash_flow_amount(flow.get("flow_type"), flow.get("amount")))
    for trade in trades_as_of:  # already filtered ≤ d
        amount = _to_float(trade.get("amount")) or (_to_float(trade.get("price")) * _to_float(trade.get("quantity")))
        fee = _to_float(trade.get("fee"))
        tax = _to_float(trade.get("tax"))
        side = str(trade.get("side") or "").upper()
        if side == "BUY":
            cash -= amount + fee + tax
        elif side == "SELL":
            cash += amount - fee - tax
    return cash


def _month_end_trading_days(start: date, end: date) -> list[date]:
    rows = fetch_all(
        """
        SELECT MAX(cal_date)::date AS d
        FROM trade_calendar
        WHERE exchange = 'SSE'
          AND CAST(is_open AS text) IN ('1', 't', 'true')
          AND cal_date BETWEEN :start AND :end
        GROUP BY date_trunc('month', cal_date)
        ORDER BY 1
        """,
        {"start": start, "end": end},
    )
    return [row["d"] for row in rows if row.get("d")]


# perf 修车 F9:有界回看窗——2019 停复牌新规下重大重组停牌上限 25 个交易日(≈35-40 自然日),
# 60 自然日覆盖足;超窗 = 该票该期无可用价(走既有「无 close → 不进分母」missing 路径·不造价)。
# 同时是批量查询的扫描下界(仅相对最早边界·非全史下界:边界本身仍可任意早)。
_CLOSE_LOOKBACK_DAYS = 60


def _closes_for_boundaries(codes: list[str], boundaries: list[date]) -> dict[date, dict[str, float]]:
    """一次取全边界收盘(F9:替代 per-boundary 循环查询);每 (code, boundary) 取回看窗内
    最近 close(bisect 内存解析)。"""
    if not codes or not boundaries:
        return {}
    lo = min(boundaries) - timedelta(days=_CLOSE_LOOKBACK_DAYS)
    hi = max(boundaries)
    rows = fetch_all(
        """
        SELECT ts_code, trade_date::date AS trade_date, close::double precision AS close
        FROM ts_daily_quotes
        WHERE ts_code = ANY(:codes)
          AND trade_date > :lo
          AND trade_date <= :hi
          AND close > 0
        ORDER BY ts_code, trade_date
        """,
        {"codes": [str(c).upper() for c in codes], "lo": lo, "hi": hi},
    )
    by_code: dict[str, tuple[list[date], list[float]]] = {}
    for row in rows:
        if row.get("close") is None:
            continue
        dates, closes = by_code.setdefault(str(row["ts_code"]).upper(), ([], []))
        dates.append(row["trade_date"])
        closes.append(float(row["close"]))
    out: dict[date, dict[str, float]] = {d: {} for d in boundaries}
    for code, (dates, closes) in by_code.items():
        for d in boundaries:
            i = bisect_right(dates, d) - 1
            if i >= 0 and (d - dates[i]).days <= _CLOSE_LOOKBACK_DAYS:
                out[d][code] = closes[i]
    return out


# --------------------------------------------------------------------------- #
# adapter: engine linked_attribution → frontend attributionSchema (× 100)
# --------------------------------------------------------------------------- #
def adapt_attribution_report(report: dict[str, Any], *, start: date, end: date) -> dict[str, Any]:
    linked = report.get("linked_attribution") or {}
    missing = report.get("missing") or {}
    factor_contribs = linked.get("factor_contributions") or []
    factors = [
        {"name": fc.get("factor"), "contribution": _pct(fc.get("linked_active")), "t_stat": None}
        for fc in factor_contribs
    ]
    available = bool(factors)
    return {
        "available": available,
        "window": f"{start.isoformat()} ~ {end.isoformat()}" if available else None,
        "factors": factors if available else [],
        "specific_return": _pct((linked.get("specific") or {}).get("linked_active")),
        "total_excess": _pct(linked.get("linked_return")),
        "residual": _pct((linked.get("single_period_residual") or {}).get("linked_active")),
        "note": _note(missing) if available else "归因不可用:无可用持仓/风险模型/特异收益数据。",
    }


def _note(missing: dict[str, Any]) -> str:
    skipped = sum(len(v) if isinstance(v, (list, dict)) else 1 for v in (missing or {}).values())
    parts = []
    if skipped:
        parts.append(f"{skipped} 期缺数据(持仓/风险模型)已跳过")
    # residual is passed through honestly — the engine does NOT force it to zero by construction
    parts.append("特异收益来自冻结 specific_returns;残差透传未假装归零")
    return ";".join(parts)


def _empty(reason: str) -> dict[str, Any]:
    """DE-FAB empty-state — no fabricated factors/metrics, just an honest unavailable + reason."""
    return {
        "available": False,
        "window": None,
        "factors": [],
        "specific_return": None,
        "total_excess": None,
        "residual": None,
        "note": f"归因不可用:{reason}",
    }


def _pct(value: Any) -> float | None:
    if value is None:
        return None
    return round(float(value) * 100.0, 4)


def _to_float(value: Any) -> float:
    if value is None:
        return 0.0
    return float(value)
