"""阶段12：简易回测系统。

支持的策略：
- ma_cross   双均线金叉/死叉策略（默认 5/20）
- rsi        RSI 超卖买入、超买卖出（默认 14, 30, 70）

不引入第三方依赖，使用本地市场数据层的 daily_quotes 数据。
计算包含：总收益率、年化收益率、最大回撤、夏普比率（无风险=0）、胜率。
"""
from __future__ import annotations

import logging
from datetime import date
from datetime import datetime, timezone
from math import sqrt
from statistics import mean, pstdev
from typing import Any

from src.config import tca_config as tca_cfg
from src.infrastructure.postgres import fetch_all, fetch_val
from src.quant.tca.backtest import backtest_trade_cost, summarize_cost_events
from src.repositories.timescale_store import TimescaleAnalyticsStore
from src.services.market.price_limit import is_limit_down_by_pct, is_limit_up_by_pct
from src.services.market.price_adjustment_service import complete_qfq_rows, load_adjusted_quotes
from src.services.stock.technical_service import _to_float
from src.services.market.tradable_universe_service import tradable_snapshot


_TIMESCALE_ANALYTICS = TimescaleAnalyticsStore()
logger = logging.getLogger(__name__)
COMMISSION_RATE = 0.0003
STAMP_TAX_RATE = 0.0005
SLIPPAGE_RATE = 0.0005


def _load_series(ts_code: str, start: date | None, end: date | None, limit: int = 1500) -> list[dict[str, Any]]:
    # 修复车B SF-3:读失败不再吞成 [](假「样本不足」结果还落库)——异常上抛,仅 API 路由调用,
    # 走全局异常处理器保持 {"detail":...} 契约;失败不产出结果、不 persist。
    # 真空数据(新股/停牌窗口)仍返 [] 走「样本不足」分支(既有语义·非异常态)。
    rows = list(load_adjusted_quotes(ts_code, limit=limit, mode="qfq").get("rows") or [])
    filtered = [
        row
        for row in rows
        if (start is None or str(row.get("trade_date"))[:10] >= start.isoformat())
        and (end is None or str(row.get("trade_date"))[:10] <= end.isoformat())
    ]
    return filtered[-limit:] if filtered else []


def _complete_signal_rows(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    adjusted = bool(rows) and any(row.get("price_adjust_mode") == "qfq" for row in rows)
    return complete_qfq_rows({"rows": rows, "adjusted": adjusted, "mode": "qfq" if adjusted else "raw"})


def _degraded_signal_result(ts_code: str, strategy: str, params: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
    reason = ((meta.get("degrade_reasons") or [{}])[0]).get("reason") or "前复权行情不可用"
    logger.warning("backtest signal qfq degraded ts_code=%s strategy=%s meta=%s", ts_code, strategy, meta)
    result = {
        "ts_code": ts_code,
        "strategy": strategy,
        "params": params,
        "summary": {"samples": 0, "trades": 0, "win_rate": 0.0, "note": reason},
        "equity_curve": [],
        "trades": [],
        "degraded": True,
        "degrade_reasons": meta.get("degrade_reasons") or [],
        "price_adjustment_meta": meta,
    }
    result["timescale_synced"] = _persist_backtest_result(result)
    return result


def _summarize(equity: list[float], dates: list[str], wins: int, total_trades: int) -> dict[str, Any]:
    if not equity:
        return {
            "total_return": 0.0,
            "annual_return": 0.0,
            "max_drawdown": 0.0,
            "sharpe": 0.0,
            "trades": total_trades,
            "wins": wins,
            "win_rate": 0.0,
        }
    total_return = equity[-1] / equity[0] - 1
    # 简化年化：默认 250 个交易日。
    n = len(equity)
    annual = (1 + total_return) ** (250 / max(n, 1)) - 1
    peak = equity[0]
    max_dd = 0.0
    for value in equity:
        peak = max(peak, value)
        dd = (value - peak) / peak if peak else 0.0
        max_dd = min(max_dd, dd)
    returns = [equity[i] / equity[i - 1] - 1 for i in range(1, n)]
    sharpe = 0.0
    if returns and pstdev(returns) > 1e-9:
        sharpe = (mean(returns) / pstdev(returns)) * sqrt(250)
    win_rate = (wins / total_trades) if total_trades else 0.0
    return {
        "start_date": dates[0],
        "end_date": dates[-1],
        "samples": n,
        "total_return": total_return,
        "annual_return": annual,
        "max_drawdown": max_dd,
        "sharpe": sharpe,
        "trades": total_trades,
        "wins": wins,
        "win_rate": win_rate,
        "final_equity": equity[-1],
    }


def _run(
    ts_code: str,
    decisions: list[int],          # 与 closes 一一对应：+1 持仓、0 空仓
    closes: list[float],
    dates: list[str],
    *,
    limit_up: list[bool] | None = None,
    limit_down: list[bool] | None = None,
    limit_sources: list[str] | None = None,
    highs: list[float | None] | None = None,
    lows: list[float | None] | None = None,
    amounts: list[float | None] | None = None,
    pct_chgs: list[float | None] | None = None,
    cost_mode: str | None = None,
) -> dict[str, Any]:
    equity = 1.0
    equity_curve = [equity]
    in_position = False
    entry_price: float | None = None
    entry_idx: int | None = None
    wins = 0
    trades_log: list[dict[str, Any]] = []
    blocked_orders = {"limit_up_buy": 0, "limit_down_sell": 0, "t_plus_one_sell": 0}
    transaction_cost = 0.0
    limit_up = limit_up or [False] * len(closes)
    limit_down = limit_down or [False] * len(closes)
    highs = highs or [None] * len(closes)
    lows = lows or [None] * len(closes)
    amounts = amounts or [None] * len(closes)
    adv = _rolling_mean(amounts, tca_cfg.TCA_ADV_WINDOW_DAYS)
    sigma = _rolling_sigma(closes, tca_cfg.TCA_VOL_WINDOW_DAYS)
    cost_events: list[dict[str, Any]] = []
    entry_cost = 0.0
    # win_rate(公式科学性维修复车G ⑥·2026-07-11):胜负判定改持仓段复权收益乘子——原
    # sell_price>entry_price 为 raw 价比,跨除权(送转/分红)把断层算亏损误判胜负;trade_ret
    # 与 equity 复利链同因子累乘(pct_chg 复权优先·缺行回落 raw),>1 即胜(滑点/费用不入胜负口径)。
    trade_ret = 1.0
    for i in range(1, len(closes)):
        # 口径=**简单复利**:equity 是真实 P&L,简单复利是正确口径(对数会错)。
        # 与风险模型对数收益是不同用途、不可直接比较做归因。
        # FA3-BT-1(公式科学性维修复车F·2026-07-11):持仓收益链优先 pct_chg(已证=复权日收益·P-8),
        # raw close 环比跨除权把断层算收益(002594 raw MDD -77% vs 复权 -31%·除权假死叉);
        # pct_chg 缺行回落 raw 环比(不臆造)。开/平仓成交价仍用 raw close(交易在真实价发生·非收益基)。
        if in_position and closes[i - 1]:
            pct = pct_chgs[i] if pct_chgs is not None and i < len(pct_chgs) else None
            day_factor = (1.0 + pct / 100.0) if pct is not None else closes[i] / closes[i - 1]
            equity *= day_factor
            trade_ret *= day_factor

        target = decisions[i - 1]
        if target == 1 and not in_position:
            if limit_up[i]:
                blocked_orders["limit_up_buy"] += 1
                equity_curve.append(equity)
                continue
            in_position = True
            entry_idx = i
            trade_ret = 1.0
            event = _cost_event(dates[i], "buy", 1.0, closes[i], highs[i], lows[i], adv[i], sigma[i], mode=cost_mode)
            cost_events.append(event)
            cost_rate = float(event.get("rate") or 0.0)
            entry_cost = float(event.get("cost") or 0.0)
            entry_price = closes[i] * (1.0 + float(event.get("price_adjustment_rate") or 0.0))
            equity *= 1.0 - cost_rate
            transaction_cost += float(event.get("cost") or 0.0)
            trades_log.append({"date": dates[i], "action": "BUY", "price": entry_price, "execution": "next_trade_day_close"})
        elif target == 0 and in_position:
            if entry_idx is not None and i <= entry_idx:
                blocked_orders["t_plus_one_sell"] += 1
                equity_curve.append(equity)
                continue
            if limit_down[i]:
                blocked_orders["limit_down_sell"] += 1
                equity_curve.append(equity)
                continue
            in_position = False
            event = _cost_event(dates[i], "sell", 1.0, closes[i], highs[i], lows[i], adv[i], sigma[i], mode=cost_mode)
            cost_events.append(event)
            cost_rate = float(event.get("rate") or 0.0)
            sell_price = closes[i] * (1.0 - float(event.get("price_adjustment_rate") or 0.0))
            equity *= 1.0 - cost_rate
            transaction_cost += float(event.get("cost") or 0.0)
            if trade_ret > 1.0:
                wins += 1
            trades_log.append({"date": dates[i], "action": "SELL", "price": sell_price, "entry_price": entry_price, "cost": entry_cost + float(event.get("cost") or 0.0)})
            entry_price = None
            entry_idx = None
        equity_curve.append(equity)

    # 强制平仓
    if in_position and entry_price is not None:
        if limit_down[-1]:
            blocked_orders["limit_down_sell"] += 1
        else:
            event = _cost_event(dates[-1], "sell", 1.0, closes[-1], highs[-1], lows[-1], adv[-1], sigma[-1], mode=cost_mode)
            cost_events.append(event)
            cost_rate = float(event.get("rate") or 0.0)
            sell_price = closes[-1] * (1.0 - float(event.get("price_adjustment_rate") or 0.0))
            equity *= 1.0 - cost_rate
            equity_curve[-1] = equity
            transaction_cost += float(event.get("cost") or 0.0)
            if trade_ret > 1.0:
                wins += 1
            trades_log.append({"date": dates[-1], "action": "FORCE_SELL", "price": sell_price, "entry_price": entry_price, "cost": entry_cost + float(event.get("cost") or 0.0)})

    total_trades = sum(1 for log in trades_log if log["action"] in ("SELL", "FORCE_SELL"))
    summary = _summarize(equity_curve, dates, wins, total_trades)
    summary["ts_code"] = ts_code
    return {
        "summary": summary,
        "equity_curve": [{"date": d, "equity": e} for d, e in zip(dates, equity_curve)],
        "trades": trades_log,
        "execution": {
            **_execution_assumptions(),
            "blocked_orders": blocked_orders,
            "transaction_cost": round(transaction_cost, 6),
            "cost_breakdown": summarize_cost_events(cost_events),
            "limit_source": _limit_source_breakdown(limit_sources),
        },
    }


def _limit_source_breakdown(sources: list[str] | None) -> dict[str, int]:
    """涨跌停判定来源占比(诚实透明):limit_price=真实价、board_tier_fallback=板档兜底。"""
    sources = sources or []
    limit_price = sum(1 for s in sources if s == "limit_price")
    return {
        "limit_price": limit_price,
        "board_tier_fallback": len(sources) - limit_price,
        "bars": len(sources),
    }


def backtest_ma_cross(
    ts_code: str,
    *,
    fast: int = 5,
    slow: int = 20,
    start: date | None = None,
    end: date | None = None,
    limit: int = 500,
) -> dict[str, Any]:
    tradable = _backtest_tradable_gate(ts_code, as_of_date=end)
    if tradable.get("can_enter") is False:
        result = _empty_untradable_result(ts_code, "ma_cross", {"fast": fast, "slow": slow}, tradable)
        result["timescale_synced"] = _persist_backtest_result(result)
        return result
    rows = _load_series(ts_code, start, end, limit=limit)
    # 修复车C DF-1:NULL 收盘剔行——原 or 0.0 在 0 元价开平仓毒化回测(读口已过滤·此处防御其他行源)
    rows = [r for r in rows if _to_float(r.get("close")) is not None]
    signal_rows, qfq_meta = _complete_signal_rows(rows)
    if qfq_meta["degraded"]:
        return _degraded_signal_result(ts_code, "ma_cross", {"fast": fast, "slow": slow}, qfq_meta)
    dates = [str(r["trade_date"])[:10] for r in rows]
    closes = [_to_float(r.get("close")) for r in rows]
    signal_closes = [_to_float(r.get("close_adj")) for r in signal_rows]
    highs = [_to_float(r.get("high")) for r in rows]
    lows = [_to_float(r.get("low")) for r in rows]
    amounts = [_to_float(r.get("amount")) for r in rows]
    pct_chgs = [_to_float(r.get("pct_chg")) for r in rows]
    limit_up, limit_down, limit_sources = _limit_flags(rows, ts_code, _stock_name(ts_code))
    if len(signal_closes) < slow + 2:
        result = {
            "ts_code": ts_code,
            "strategy": "ma_cross",
            "params": {"fast": fast, "slow": slow},
            "summary": {"samples": len(closes), "trades": 0, "win_rate": 0.0, "note": "样本不足"},
            "equity_curve": [],
            "trades": [],
        }
        result["timescale_synced"] = _persist_backtest_result(result)
        return result

    from src.services.stock.technical_service import _sma

    ma_fast = _sma(signal_closes, fast)
    ma_slow = _sma(signal_closes, slow)
    decisions: list[int] = []
    pos = 0
    for i in range(len(closes)):
        if ma_fast[i] is None or ma_slow[i] is None:
            decisions.append(0)
            continue
        if ma_fast[i] > ma_slow[i]:
            pos = 1
        elif ma_fast[i] < ma_slow[i]:
            pos = 0
        decisions.append(pos)
    result = _run(ts_code, decisions, closes, dates, limit_up=limit_up, limit_down=limit_down, limit_sources=limit_sources, highs=highs, lows=lows, amounts=amounts, pct_chgs=pct_chgs)
    result["strategy"] = "ma_cross"
    result["params"] = {"fast": fast, "slow": slow}
    result["degraded"] = False
    result["degrade_reasons"] = []
    result["price_adjustment_meta"] = qfq_meta
    result["timescale_synced"] = _persist_backtest_result(result)
    return result


def backtest_rsi(
    ts_code: str,
    *,
    period: int = 14,
    oversold: float = 30.0,
    overbought: float = 70.0,
    start: date | None = None,
    end: date | None = None,
    limit: int = 500,
) -> dict[str, Any]:
    tradable = _backtest_tradable_gate(ts_code, as_of_date=end)
    if tradable.get("can_enter") is False:
        result = _empty_untradable_result(ts_code, "rsi", {"period": period, "oversold": oversold, "overbought": overbought}, tradable)
        result["timescale_synced"] = _persist_backtest_result(result)
        return result
    rows = _load_series(ts_code, start, end, limit=limit)
    # 修复车C DF-1:NULL 收盘剔行——原 or 0.0 在 0 元价开平仓毒化回测(读口已过滤·此处防御其他行源)
    rows = [r for r in rows if _to_float(r.get("close")) is not None]
    signal_rows, qfq_meta = _complete_signal_rows(rows)
    if qfq_meta["degraded"]:
        return _degraded_signal_result(
            ts_code,
            "rsi",
            {"period": period, "oversold": oversold, "overbought": overbought},
            qfq_meta,
        )
    dates = [str(r["trade_date"])[:10] for r in rows]
    closes = [_to_float(r.get("close")) for r in rows]
    signal_closes = [_to_float(r.get("close_adj")) for r in signal_rows]
    highs = [_to_float(r.get("high")) for r in rows]
    lows = [_to_float(r.get("low")) for r in rows]
    amounts = [_to_float(r.get("amount")) for r in rows]
    pct_chgs = [_to_float(r.get("pct_chg")) for r in rows]
    limit_up, limit_down, limit_sources = _limit_flags(rows, ts_code, _stock_name(ts_code))
    if len(signal_closes) < period + 5:
        result = {
            "ts_code": ts_code,
            "strategy": "rsi",
            "params": {"period": period, "oversold": oversold, "overbought": overbought},
            "summary": {"samples": len(closes), "trades": 0, "win_rate": 0.0, "note": "样本不足"},
            "equity_curve": [],
            "trades": [],
        }
        result["timescale_synced"] = _persist_backtest_result(result)
        return result

    from src.services.stock.technical_service import _rsi

    rsi = _rsi(signal_closes, period)
    decisions: list[int] = []
    pos = 0
    for value in rsi:
        if value is None:
            decisions.append(pos)
            continue
        if value <= oversold:
            pos = 1
        elif value >= overbought:
            pos = 0
        decisions.append(pos)
    result = _run(ts_code, decisions, closes, dates, limit_up=limit_up, limit_down=limit_down, limit_sources=limit_sources, highs=highs, lows=lows, amounts=amounts, pct_chgs=pct_chgs)
    result["strategy"] = "rsi"
    result["params"] = {"period": period, "oversold": oversold, "overbought": overbought}
    result["degraded"] = False
    result["degrade_reasons"] = []
    result["price_adjustment_meta"] = qfq_meta
    result["timescale_synced"] = _persist_backtest_result(result)
    return result


def _backtest_tradable_gate(ts_code: str, *, as_of_date: date | None) -> dict[str, Any]:
    try:
        return tradable_snapshot(ts_code, as_of_date=as_of_date)
    except Exception:  # noqa: BLE001
        return {"ts_code": ts_code, "is_tradable": None, "can_enter": None, "can_exit": None, "reasons": ["tradable_check_unavailable"]}


def _empty_untradable_result(ts_code: str, strategy: str, params: dict[str, Any], tradable: dict[str, Any]) -> dict[str, Any]:
    return {
        "ts_code": ts_code,
        "strategy": strategy,
        "params": params,
        "summary": {"samples": 0, "trades": 0, "win_rate": 0.0, "note": "可交易域过滤：标的当前不可入场"},
        "equity_curve": [],
        "trades": [],
        "tradable_universe": tradable,
        "execution": _execution_assumptions(),
    }


def _execution_assumptions() -> dict[str, Any]:
    return {
        "t_plus_one": True,
        "price_basis": "close_to_close_next_trade_day_execution",
        "commission_rate_buy": COMMISSION_RATE,
        "commission_rate_sell": COMMISSION_RATE,
        "stamp_tax_rate_sell": STAMP_TAX_RATE,
        "stamp_tax_rate_sell_before_20230828": tca_cfg.TCA_STAMP_TAX_RATE_SELL_BEFORE_20230828,
        "stamp_tax_rate_sell_after_20230828": tca_cfg.TCA_STAMP_TAX_RATE_SELL_AFTER_20230828,
        "stamp_tax_cutover": tca_cfg.TCA_STAMP_TAX_CHANGE_DATE.isoformat(),
        "slippage_rate_each_side": SLIPPAGE_RATE,
        "tca_backtest_cost_mode": tca_cfg.TCA_BACKTEST_COST_MODE,
        "limit_up_buy_block": True,
        "limit_down_sell_block": True,
    }


def _cost_event(
    date_text: str,
    side: str,
    notional: float,
    price: float,
    high: float | None,
    low: float | None,
    adv: float | None,
    sigma: float | None,
    *,
    mode: str | None,
) -> dict[str, Any]:
    return backtest_trade_cost(
        as_of=date.fromisoformat(str(date_text)[:10]),
        side=side,
        notional=notional,
        price=price,
        high=high,
        low=low,
        adv_notional=adv,
        sigma=sigma,
        mode=mode,
        legacy_commission_rate=COMMISSION_RATE,
        legacy_slippage_rate=SLIPPAGE_RATE,
    )


def _rolling_mean(values: list[float | None], window: int) -> list[float | None]:
    out: list[float | None] = []
    for idx in range(len(values)):
        sample = [value for value in values[max(0, idx - window + 1) : idx + 1] if value is not None]
        out.append(sum(sample) / len(sample) if len(sample) >= window else None)
    return out


def _rolling_sigma(closes: list[float], window: int) -> list[float | None]:
    returns: list[float | None] = [None]
    for idx in range(1, len(closes)):
        previous = closes[idx - 1]
        current = closes[idx]
        returns.append(current / previous - 1.0 if previous > 0 and current > 0 else None)
    out: list[float | None] = []
    for idx in range(len(returns)):
        sample = [value for value in returns[max(0, idx - window + 1) : idx + 1] if value is not None]
        out.append(pstdev(sample) if len(sample) >= window else None)
    return out


def _stock_name(ts_code: str) -> str:
    """取股票名(板档兜底判 ST 用)。查不到 → 空串(兜底按代码前缀分板)。"""
    try:
        return str(fetch_val("SELECT name FROM stock_metadata WHERE ts_code = :ts_code", {"ts_code": str(ts_code or "").upper()}) or "")
    except Exception:  # noqa: BLE001 - 名字取不到不阻塞回测
        return ""


def _load_limit_map(ts_code: str, dates: list[str]) -> dict[str, dict[str, Any]]:
    """某股一段交易日的真实涨跌停价 {date: {up_limit, down_limit}}(ts_daily_limits·权威)。"""
    clean = [d for d in dates if d]
    if not clean:
        return {}
    try:
        rows = fetch_all(
            "SELECT trade_date, up_limit, down_limit FROM ts_daily_limits WHERE ts_code = :ts_code AND trade_date = ANY(:dates)",
            {"ts_code": str(ts_code or "").upper(), "dates": clean},
        )
    except Exception:  # noqa: BLE001 - 无 limit 数据 → 全走板档兜底
        return {}
    return {str(r.get("trade_date"))[:10]: r for r in rows}


def _limit_flags(rows: list[dict[str, Any]], ts_code: str, name: str = "") -> tuple[list[bool], list[bool], list[str]]:
    """逐日涨跌停判定(**数据驱动优先**):有真实 limit 价 → close≥up_limit;无 → 板档兜底(price_limit helper)。

    第三返回值 limit_source 逐日标判定来源(``limit_price`` | ``board_tier_fallback``、诚实透明)。
    """
    limit_map = _load_limit_map(ts_code, [str(r.get("trade_date"))[:10] for r in rows])
    up: list[bool] = []
    down: list[bool] = []
    sources: list[str] = []
    for row in rows:
        day = str(row.get("trade_date"))[:10]
        close = _to_float(row.get("close"))
        limit_row = limit_map.get(day)
        up_limit = _to_float(limit_row.get("up_limit")) if limit_row else None
        down_limit = _to_float(limit_row.get("down_limit")) if limit_row else None
        if close is not None and up_limit is not None and down_limit is not None:
            up.append(close >= up_limit)  # 真实价·天然分档
            down.append(close <= down_limit)
            sources.append("limit_price")
            continue
        pct = _to_float(row.get("pct_chg"))
        pre_close = _to_float(row.get("pre_close"))
        if pct is None and close is not None and pre_close not in (None, 0):
            pct = (close / float(pre_close) - 1.0) * 100.0
        pct_frac = (pct or 0.0) / 100.0
        up.append(is_limit_up_by_pct(pct_frac, ts_code, name))
        down.append(is_limit_down_by_pct(pct_frac, ts_code, name))
        sources.append("board_tier_fallback")
    return up, down, sources


def _persist_backtest_result(result: dict[str, Any]) -> dict[str, Any]:
    run_at = datetime.now(timezone.utc).replace(microsecond=0)
    result["run_at"] = run_at.isoformat()
    try:
        synced = _TIMESCALE_ANALYTICS.insert_backtest_result(
            result,
            ingest_batch_id=f"backtest:{result.get('strategy')}:{result.get('ts_code')}:{run_at.isoformat()}",
        )
    except Exception as exc:  # noqa: BLE001
        return {"runs": 0, "equity_points": 0, "error": str(exc)[:160]}
    result["run_id"] = synced.get("run_id")
    return synced
