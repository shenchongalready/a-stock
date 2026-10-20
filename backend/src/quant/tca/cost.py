"""Pure transaction-cost components."""

from __future__ import annotations

import math
from typing import Any

from src.quant.tca.common import insufficient, number, safe_rate


def explicit_fee_components(
    *,
    notional: float | int | None,
    side: str,
    commission_rate: float | int | None,
    stamp_tax_rate: float | int | None,
    transfer_rate: float | int | None,
    exchange_rate: float | int | None,
) -> dict[str, Any]:
    """Return explicit fee components for one trade.

    Stamp tax is applied only to sells. The caller chooses the date-correct
    stamp rate; this pure kernel only consumes the rate.
    """

    trade_notional = number(notional, minimum=0.0)
    side_key = str(side or "").lower()
    if side_key not in {"buy", "sell"}:
        return insufficient("explicit_fee", "invalid_side")
    rate_inputs = {
        "commission_rate": commission_rate,
        "transfer_rate": transfer_rate,
        "exchange_rate": exchange_rate,
    }
    if side_key == "sell":
        rate_inputs["stamp_tax_rate"] = stamp_tax_rate
    reasons = [f"invalid_{name}" for name, value in rate_inputs.items() if number(value, minimum=0.0) is None]
    if trade_notional is None:
        reasons.append("invalid_notional")
    if reasons:
        return insufficient("explicit_fee", *reasons)
    commission = float(trade_notional) * float(commission_rate)
    stamp = float(trade_notional) * float(stamp_tax_rate) if side_key == "sell" else 0.0
    transfer = float(trade_notional) * float(transfer_rate)
    exchange = float(trade_notional) * float(exchange_rate)
    total = commission + stamp + transfer + exchange
    return {
        "component": "explicit_fee",
        "status": "ok",
        "side": side_key,
        "cost": total,
        "rate": safe_rate(total, float(trade_notional)),
        "components": {
            "commission": commission,
            "stamp_tax": stamp,
            "transfer": transfer,
            "exchange": exchange,
        },
    }


def spread_cost(
    *,
    notional: float | int | None,
    method: str,
    high: float | int | None = None,
    low: float | int | None = None,
    reference_price: float | int | None = None,
) -> dict[str, Any]:
    """Estimate one-way spread cost.

    ``high_low_proxy`` uses half the daily range over reference price as a
    low-confidence estimate. ``off`` returns insufficient rather than filling a
    hidden default.
    """

    method_key = str(method or "").lower()
    if method_key == "off":
        return insufficient("spread", "spread_method_off", method=method_key)
    if method_key != "high_low_proxy":
        return insufficient("spread", "unsupported_spread_method", method=method_key)
    trade_notional = number(notional, minimum=0.0)
    high_value = number(high, minimum=0.0, strict=True)
    low_value = number(low, minimum=0.0, strict=True)
    ref = number(reference_price, minimum=0.0, strict=True)
    reasons: list[str] = []
    if trade_notional is None:
        reasons.append("invalid_notional")
    if high_value is None:
        reasons.append("invalid_high")
    if low_value is None:
        reasons.append("invalid_low")
    if ref is None:
        reasons.append("invalid_reference_price")
    if high_value is not None and low_value is not None and high_value < low_value:
        reasons.append("high_below_low")
    if reasons:
        return insufficient("spread", *reasons, method=method_key)
    rate = max(float(high_value) - float(low_value), 0.0) / (2.0 * float(ref))
    return {
        "component": "spread",
        "status": "ok",
        "method": method_key,
        "estimated": True,
        "confidence": "low",
        "cost": float(trade_notional) * rate,
        "rate": rate,
    }


def participation_rate(*, order_notional: float | int | None, adv_notional: float | int | None) -> dict[str, Any]:
    order = number(order_notional, minimum=0.0)
    adv = number(adv_notional, minimum=0.0, strict=True)
    reasons = []
    if order is None:
        reasons.append("invalid_order_notional")
    if adv is None:
        reasons.append("invalid_adv_notional")
    if reasons:
        return insufficient("participation", *reasons)
    return {"component": "participation", "status": "ok", "participation_rate": float(order) / float(adv)}


def market_impact_cost(
    *,
    notional: float | int | None,
    adv_notional: float | int | None,
    sigma: float | int | None,
    impact_coefficient: float | int | None,
) -> dict[str, Any]:
    """Square-root market impact cost with a research-prior coefficient."""

    trade_notional = number(notional, minimum=0.0)
    coeff = number(impact_coefficient, minimum=0.0)
    vol = number(sigma, minimum=0.0)
    if trade_notional == 0 and coeff is not None and vol is not None:
        return _impact_result(0.0, 0.0, 0.0)
    adv = number(adv_notional, minimum=0.0, strict=True)
    reasons: list[str] = []
    if trade_notional is None:
        reasons.append("invalid_notional")
    if adv is None:
        reasons.append("invalid_adv_notional")
    if vol is None:
        reasons.append("invalid_sigma")
    if coeff is None:
        reasons.append("invalid_impact_coefficient")
    if reasons:
        return insufficient("market_impact", *reasons, coefficient_status="research_prior")
    participation = float(trade_notional) / float(adv)
    rate = float(coeff) * float(vol) * math.sqrt(participation)
    return _impact_result(float(trade_notional) * rate, rate, participation)


def _impact_result(cost: float, rate: float, participation: float) -> dict[str, Any]:
    return {
        "component": "market_impact",
        "status": "ok",
        "cost": cost,
        "rate": rate,
        "participation_rate": participation,
        "coefficient_status": "research_prior",
    }
