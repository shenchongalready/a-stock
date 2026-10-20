"""阶段12：技术指标体系（MA / EMA / MACD / RSI / 布林带）+ 量化信号。

只使用标准库与本地市场数据层的 daily_quotes，输出可解释的信号。
"""
from __future__ import annotations

import logging
from statistics import mean, pstdev
from typing import Any

from src.services.market.price_adjustment_service import complete_qfq_rows, load_adjusted_quotes
from src.utils.coercion import to_float_loose as _to_float


logger = logging.getLogger(__name__)


def _sma(series: list[float], window: int) -> list[float | None]:
    out: list[float | None] = [None] * len(series)
    if window <= 0:
        return out
    s = 0.0
    for i, v in enumerate(series):
        s += v
        if i >= window:
            s -= series[i - window]
        if i >= window - 1:
            out[i] = s / window
    return out


def _ema(series: list[float], window: int) -> list[float | None]:
    out: list[float | None] = [None] * len(series)
    if not series or window <= 0:
        return out
    k = 2 / (window + 1)
    ema_prev: float | None = None
    for i, v in enumerate(series):
        if ema_prev is None:
            if i >= window - 1:
                ema_prev = mean(series[i - window + 1 : i + 1])
                out[i] = ema_prev
        else:
            ema_prev = v * k + ema_prev * (1 - k)
            out[i] = ema_prev
    return out


def _rsi(series: list[float], window: int = 14) -> list[float | None]:
    out: list[float | None] = [None] * len(series)
    if len(series) <= window:
        return out
    gains = 0.0
    losses = 0.0
    for i in range(1, window + 1):
        diff = series[i] - series[i - 1]
        if diff >= 0:
            gains += diff
        else:
            losses -= diff
    avg_gain = gains / window
    avg_loss = losses / window
    out[window] = _rsi_value(avg_gain, avg_loss)
    for i in range(window + 1, len(series)):
        diff = series[i] - series[i - 1]
        gain = max(diff, 0.0)
        loss = max(-diff, 0.0)
        avg_gain = (avg_gain * (window - 1) + gain) / window
        avg_loss = (avg_loss * (window - 1) + loss) / window
        out[i] = _rsi_value(avg_gain, avg_loss)
    return out


def _rsi_value(avg_gain: float, avg_loss: float) -> float:
    if avg_gain == 0 and avg_loss == 0:
        return 50.0
    if avg_loss == 0:
        return 100.0
    if avg_gain == 0:
        return 0.0
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def _macd(series: list[float], fast: int = 12, slow: int = 26, signal: int = 9) -> dict[str, list[float | None]]:
    ema_fast = _ema(series, fast)
    ema_slow = _ema(series, slow)
    dif: list[float | None] = [
        (f - s) if (f is not None and s is not None) else None for f, s in zip(ema_fast, ema_slow)
    ]
    valid = [(i, v) for i, v in enumerate(dif) if v is not None]
    dea: list[float | None] = [None] * len(series)
    if len(valid) >= signal:
        first_idx = valid[signal - 1][0]
        window_vals = [v for _, v in valid[:signal]]
        dea_prev = mean(window_vals)
        dea[first_idx] = dea_prev
        k = 2 / (signal + 1)
        for idx, value in valid[signal:]:
            dea_prev = value * k + dea_prev * (1 - k)
            dea[idx] = dea_prev
    histogram: list[float | None] = [
        ((d - e) * 2) if (d is not None and e is not None) else None for d, e in zip(dif, dea)
    ]
    return {"dif": dif, "dea": dea, "histogram": histogram}


def _bollinger(series: list[float], window: int = 20, k: float = 2.0) -> dict[str, list[float | None]]:
    middle = _sma(series, window)
    upper: list[float | None] = [None] * len(series)
    lower: list[float | None] = [None] * len(series)
    for i in range(len(series)):
        if i + 1 < window:
            continue
        window_slice = series[i - window + 1 : i + 1]
        std = pstdev(window_slice)
        upper[i] = middle[i] + k * std if middle[i] is not None else None
        lower[i] = middle[i] - k * std if middle[i] is not None else None
    return {"middle": middle, "upper": upper, "lower": lower}


def _load_close_series(ts_code: str, limit: int = 250) -> tuple[list[str], list[float], dict[str, Any]]:
    adjusted = load_adjusted_quotes(ts_code, limit=limit, mode="qfq")
    rows, qfq_meta = complete_qfq_rows(adjusted)
    adjusted = {
        **adjusted,
        "degraded": qfq_meta["degraded"],
        "degrade_reasons": qfq_meta["degrade_reasons"],
        "qfq_coverage": qfq_meta,
    }
    if qfq_meta["degraded"]:
        logger.warning("technical signal qfq degraded ts_code=%s meta=%s", ts_code, qfq_meta)
    # 修复车C DF-1:NULL 收盘剔行(仿 estimation_panel 口径)——原 or 0.0 把缺值变 0 元价,
    # 一条 NULL 毒化 MA/EMA/MACD/RSI/Boll 全线(视作跌 100%);dates/closes 平行数组同剔保对齐
    priced = [
        (str(r["trade_date"])[:10], value)
        for r in rows
        for value in (_to_float(r.get("close_adj")),)
        if value is not None
    ]
    dates = [d for d, _ in priced]
    closes = [c for _, c in priced]
    return dates, closes, adjusted


def compute_indicators(ts_code: str, limit: int = 250) -> dict[str, Any]:
    """返回 MA5/MA10/MA20/MA60、EMA12/EMA26、MACD、RSI14、Bollinger 等指标的时间序列。"""
    dates, closes, adjusted = _load_close_series(ts_code, limit=limit)
    result: dict[str, Any] = {
        "ts_code": ts_code,
        "samples": len(closes),
        "dates": dates,
        "close": closes,
        # 请求口径恒为 qfq；缺因子时 rows 已清空并以 degraded 上浮，绝不暗示回落 raw 计算。
        "price_adjust_mode": "qfq",
        "price_adjusted": bool(adjusted.get("adjusted")),
        "adj_factor_samples": adjusted.get("adj_factor_samples"),
        "degraded": bool(adjusted.get("degraded")),
        "degrade_reasons": adjusted.get("degrade_reasons") or [],
        "price_adjustment_meta": adjusted.get("qfq_coverage") or {},
    }
    if not closes:
        return result
    result["ma5"] = _sma(closes, 5)
    result["ma10"] = _sma(closes, 10)
    result["ma20"] = _sma(closes, 20)
    result["ma60"] = _sma(closes, 60)
    result["ema12"] = _ema(closes, 12)
    result["ema26"] = _ema(closes, 26)
    result["macd"] = _macd(closes)
    result["rsi14"] = _rsi(closes, 14)
    result["bollinger"] = _bollinger(closes, 20, 2.0)
    return result


def detect_signals(ts_code: str, limit: int = 250) -> dict[str, Any]:
    """基于上面的指标识别若干量化信号：金叉/死叉、RSI 极端、布林突破。"""
    indicators = compute_indicators(ts_code, limit)
    if indicators.get("samples", 0) < 30:
        return {
            "ts_code": ts_code,
            "samples": indicators.get("samples", 0),
            "signals": [],
            "reason": "前复权数据不足" if indicators.get("degraded") else "数据不足",
            "degraded": bool(indicators.get("degraded")),
            "degrade_reasons": indicators.get("degrade_reasons") or [],
            "price_adjustment_meta": indicators.get("price_adjustment_meta") or {},
        }

    closes = indicators["close"]
    dates = indicators["dates"]
    ma5, ma20 = indicators["ma5"], indicators["ma20"]
    macd = indicators["macd"]
    rsi = indicators["rsi14"]
    boll = indicators["bollinger"]

    signals: list[dict[str, Any]] = []
    n = len(closes)

    # MA 金叉 / 死叉（MA5 vs MA20）
    if ma5[-1] is not None and ma20[-1] is not None and ma5[-2] is not None and ma20[-2] is not None:
        if ma5[-2] <= ma20[-2] and ma5[-1] > ma20[-1]:
            signals.append({"date": dates[-1], "type": "MA_GOLDEN_CROSS", "direction": "BULLISH", "detail": "MA5 上穿 MA20"})
        elif ma5[-2] >= ma20[-2] and ma5[-1] < ma20[-1]:
            signals.append({"date": dates[-1], "type": "MA_DEATH_CROSS", "direction": "BEARISH", "detail": "MA5 下穿 MA20"})

    # MACD 金叉 / 死叉
    dif = macd["dif"]
    dea = macd["dea"]
    if dif[-1] is not None and dea[-1] is not None and dif[-2] is not None and dea[-2] is not None:
        if dif[-2] <= dea[-2] and dif[-1] > dea[-1]:
            signals.append({"date": dates[-1], "type": "MACD_GOLDEN_CROSS", "direction": "BULLISH", "detail": "DIF 上穿 DEA"})
        elif dif[-2] >= dea[-2] and dif[-1] < dea[-1]:
            signals.append({"date": dates[-1], "type": "MACD_DEATH_CROSS", "direction": "BEARISH", "detail": "DIF 下穿 DEA"})

    # RSI 极端
    last_rsi = rsi[-1]
    if last_rsi is not None:
        if last_rsi >= 70:
            signals.append({"date": dates[-1], "type": "RSI_OVERBOUGHT", "direction": "BEARISH", "detail": f"RSI14={last_rsi:.2f} >= 70"})
        elif last_rsi <= 30:
            signals.append({"date": dates[-1], "type": "RSI_OVERSOLD", "direction": "BULLISH", "detail": f"RSI14={last_rsi:.2f} <= 30"})

    # 布林突破
    upper = boll["upper"][-1]
    lower = boll["lower"][-1]
    close = closes[-1]
    has_band_width = upper is not None and lower is not None and upper > lower
    if has_band_width and close > upper:
        signals.append({"date": dates[-1], "type": "BOLL_UPPER_BREAK", "direction": "BEARISH", "detail": f"突破上轨 {upper:.4f}"})
    elif has_band_width and close < lower:
        signals.append({"date": dates[-1], "type": "BOLL_LOWER_BREAK", "direction": "BULLISH", "detail": f"跌破下轨 {lower:.4f}"})

    return {
        "ts_code": ts_code,
        "samples": indicators.get("samples", 0),
        "latest_date": dates[-1],
        "latest_close": closes[-1],
        "signals": signals,
        "degraded": bool(indicators.get("degraded")),
        "degrade_reasons": indicators.get("degrade_reasons") or [],
        "price_adjustment_meta": indicators.get("price_adjustment_meta") or {},
        "snapshot": {
            "ma5": ma5[-1],
            "ma20": ma20[-1],
            "ma60": indicators["ma60"][-1],
            "macd_dif": dif[-1],
            "macd_dea": dea[-1],
            "rsi14": last_rsi,
            "boll_upper": upper,
            "boll_lower": lower,
        },
    }
