from __future__ import annotations

from typing import Any, Literal

from src.utils.coercion import to_float as _to_float


AdjustMode = Literal["raw", "qfq", "hfq"]


def _adjust(value: Any, factor: float | None, anchor: float | None, mode: AdjustMode) -> float | None:
    raw = _to_float(value)
    if raw is None:
        return None
    if mode == "raw" or factor in (None, 0):
        return raw
    if mode == "qfq":
        return raw * factor / anchor if anchor not in (None, 0) else raw
    if mode == "hfq":
        return raw * factor
    return raw


def load_adjusted_quotes(ts_code: str, *, limit: int = 260, mode: AdjustMode = "qfq") -> dict[str, Any]:
    """Return chronological quote rows with raw and adjusted OHLC fields.

    `qfq` keeps the latest available close unchanged, which makes it suitable
    for current-price reports, moving averages, recent returns, and drawdowns.
    """
    from src.services.market.market_data_service import list_adj_factors, list_daily_quotes

    quote_rows = list_daily_quotes(ts_code, limit=limit)
    factor_rows = list_adj_factors(ts_code, limit=limit)
    return adjust_quotes_from_rows(ts_code, quote_rows=quote_rows, factor_rows=factor_rows, mode=mode)


def adjust_quotes_from_rows(
    ts_code: str,
    *,
    quote_rows: list[dict[str, Any]],
    factor_rows: list[dict[str, Any]],
    mode: AdjustMode = "qfq",
) -> dict[str, Any]:
    """Pure in-memory adjust (③-2 批量预取复用):接受已取的 quote_rows(DESC)+factor_rows(DESC),逐字搬自
    load_adjusted_quotes 的变换段(reversal + qfq 锚定),不再触 DB。批量调用方喂全 universe 切片,与单股
    load_adjusted_quotes 输出 byte 等价(同 reversal/anchor/_adjust/缺因子计数)。"""
    factors_by_date = {str(row.get("trade_date"))[:10]: row.get("adj_factor") for row in factor_rows}
    rows = [{**row, "adj_factor": factors_by_date.get(str(row.get("trade_date"))[:10])} for row in quote_rows]

    rows = list(reversed(rows))
    factors = [_to_float(row.get("adj_factor")) for row in rows]
    present_factors = [value for value in factors if value not in (None, 0)]
    latest_factor = present_factors[-1] if present_factors else None
    first_factor = present_factors[0] if present_factors else None
    effective_mode: AdjustMode = mode if mode in {"raw", "qfq", "hfq"} else "qfq"
    if effective_mode != "raw" and latest_factor is None:
        effective_mode = "raw"

    adjusted_rows: list[dict[str, Any]] = []
    missing_factor_count = 0
    for row in rows:
        factor = _to_float(row.get("adj_factor"))
        if factor in (None, 0):
            missing_factor_count += 1
        anchor = latest_factor if effective_mode == "qfq" else first_factor
        adjusted_rows.append(
            {
                **row,
                "raw_open": _to_float(row.get("open")),
                "raw_high": _to_float(row.get("high")),
                "raw_low": _to_float(row.get("low")),
                "raw_close": _to_float(row.get("close")),
                "open_adj": _adjust(row.get("open"), factor, anchor, effective_mode),
                "high_adj": _adjust(row.get("high"), factor, anchor, effective_mode),
                "low_adj": _adjust(row.get("low"), factor, anchor, effective_mode),
                "close_adj": _adjust(row.get("close"), factor, anchor, effective_mode),
                "price_adjust_mode": effective_mode,
            }
        )

    return {
        "ts_code": ts_code,
        "mode": effective_mode,
        "requested_mode": mode,
        "rows": adjusted_rows,
        "samples": len(adjusted_rows),
        "adj_factor_samples": len(present_factors),
        "missing_factor_count": missing_factor_count,
        "latest_adj_factor": latest_factor,
        "first_adj_factor": first_factor,
        "adjusted": effective_mode != "raw",
        "source": "market_data_timescale_first",
    }


def complete_qfq_rows(adjustment: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Return rows only when the whole single-stock series has a valid qfq basis.

    Signal consumers must never mix raw rows into an otherwise adjusted series:
    one missing adjustment factor drops the stock from signal calculation and
    exposes an additive O-A style degraded payload instead of raising.
    """
    rows = list(adjustment.get("rows") or [])
    missing_rows = sum(1 for row in rows if _to_float(row.get("adj_factor")) in (None, 0))
    complete = bool(rows) and bool(adjustment.get("adjusted")) and adjustment.get("mode") == "qfq" and missing_rows == 0
    reasons: list[dict[str, Any]] = []
    if not complete:
        if not rows:
            reason = "无可用日线行情，无法构造前复权信号序列"
        elif missing_rows:
            # ADJ-T0 ④(2026-07-15 裁定):区分「尾部未追平」(缺因子行全在序列尾部=调度滞后·
            # 晨同步修后应罕见)与历史散缺——仅真实未追平时显示带具体日期的文案·不固化常态。
            factor_last_idx = max(
                (idx for idx, row in enumerate(rows) if _to_float(row.get("adj_factor")) not in (None, 0)),
                default=-1,
            )
            tail_lag = factor_last_idx >= 0 and (len(rows) - 1 - factor_last_idx) == missing_rows
            if tail_lag:
                as_of = str(rows[factor_last_idx].get("trade_date"))[:10]
                reason = f"复权因子截至 {as_of}，最新 {missing_rows} 个交易日因子未到，已剔除该票的技术信号"
            else:
                reason = f"{missing_rows}/{len(rows)} 行缺少 adj_factor，已剔除该票的技术信号"
        else:
            reason = "缺少可用 adj_factor，已剔除该票的技术信号"
        reasons.append(
            {
                "stage": "adj_factor_coverage",
                "reason": reason,
                "missing_rows": missing_rows,
                "total_rows": len(rows),
                "dropped_symbols": 1,
            }
        )
    meta = {
        "price_basis": "qfq",
        "degraded": not complete,
        "degrade_reasons": reasons,
        "missing_adj_factor_count": missing_rows,
        "total_quote_rows": len(rows),
        "eligible_quote_rows": len(rows) if complete else 0,
        "dropped_symbol_count": 0 if complete else 1,
    }
    return (rows if complete else []), meta
