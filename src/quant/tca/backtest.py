"""Backtest-facing transaction-cost helpers."""

from __future__ import annotations

from datetime import date
from typing import Any, Iterable

from src.config import tca_config as cfg
from src.quant.tca.cost import explicit_fee_components, market_impact_cost, spread_cost
from src.quant.tca.common import safe_rate


def backtest_trade_cost(
    *,
    as_of: date,
    side: str,
    notional: float,
    price: float | None = None,
    high: float | None = None,
    low: float | None = None,
    adv_notional: float | None = None,
    sigma: float | None = None,
    mode: str | None = None,
    legacy_commission_rate: float = 0.0003,
    legacy_stamp_tax_rate: float | None = None,
    legacy_slippage_rate: float = 0.0005,
) -> dict[str, Any]:
    """Return a single backtest trade cost event.

    ``legacy_flat`` preserves the old commission/stamp/slippage arithmetic.
    It now uses date-aware stamp duty by default while keeping flat slippage.
    ``componentized`` replaces flat slippage with spread + square-root impact.
    """

    mode_key = str(mode or cfg.TCA_BACKTEST_COST_MODE or "legacy_flat").lower()
    side_key = str(side or "").lower()
    if mode_key == "legacy_flat":
        return _legacy_event(
            as_of=as_of,
            side=side_key,
            notional=float(notional),
            commission_rate=legacy_commission_rate,
            stamp_tax_rate=legacy_stamp_tax_rate,
            slippage_rate=legacy_slippage_rate,
        )
    if mode_key != "componentized":
        raise ValueError("unsupported TCA_BACKTEST_COST_MODE")
    return _componentized_event(
        as_of=as_of,
        side=side_key,
        notional=float(notional),
        price=price,
        high=high,
        low=low,
        adv_notional=adv_notional,
        sigma=sigma,
    )


def summarize_cost_events(events: Iterable[dict[str, Any]]) -> dict[str, Any]:
    rows = [dict(event) for event in events]
    components: dict[str, float] = {}
    status_counts: dict[str, int] = {}
    total_cost = 0.0
    for event in rows:
        total_cost += float(event.get("cost") or 0.0)
        status = str(event.get("status") or "unknown")
        status_counts[status] = status_counts.get(status, 0) + 1
        for name, value in (event.get("component_costs") or {}).items():
            components[str(name)] = components.get(str(name), 0.0) + float(value or 0.0)
    mode = str(rows[0].get("mode")) if rows else cfg.TCA_BACKTEST_COST_MODE
    return {
        "mode": mode,
        "status": "ok" if rows and status_counts.get("ok") == len(rows) else "partial" if rows else "empty",
        "total_cost": total_cost,
        "components": components,
        "event_count": len(rows),
        "status_counts": status_counts,
        "events_sample": rows[:20],
        "estimated": mode == "componentized",
    }


def _legacy_event(
    *,
    as_of: date,
    side: str,
    notional: float,
    commission_rate: float,
    stamp_tax_rate: float | None,
    slippage_rate: float,
) -> dict[str, Any]:
    stamp = (_stamp_tax_rate(as_of) if stamp_tax_rate is None else stamp_tax_rate) if side == "sell" else 0.0
    explicit = explicit_fee_components(
        notional=notional,
        side=side,
        commission_rate=commission_rate,
        stamp_tax_rate=stamp,
        transfer_rate=0.0,
        exchange_rate=0.0,
    )
    explicit_cost = float(explicit.get("cost") or 0.0)
    slippage_cost = float(notional) * float(slippage_rate)
    total = explicit_cost + slippage_cost
    return {
        "mode": "legacy_flat",
        "status": "ok",
        "as_of": as_of.isoformat(),
        "side": side,
        "notional": float(notional),
        "cost": total,
        "rate": safe_rate(total, float(notional)),
        "price_adjustment_rate": float(slippage_rate),
        "components": {"explicit_fee": explicit, "flat_slippage": {"component": "flat_slippage", "status": "ok", "cost": slippage_cost, "rate": float(slippage_rate)}},
        "component_costs": {"explicit_fee": explicit_cost, "flat_slippage": slippage_cost},
        "assumption": "legacy flat slippage preserved; stamp tax is date-aware unless explicitly overridden",
    }


def _componentized_event(
    *,
    as_of: date,
    side: str,
    notional: float,
    price: float | None,
    high: float | None,
    low: float | None,
    adv_notional: float | None,
    sigma: float | None,
) -> dict[str, Any]:
    explicit = explicit_fee_components(
        notional=notional,
        side=side,
        commission_rate=cfg.TCA_COMMISSION_RATE_BUY if side == "buy" else cfg.TCA_COMMISSION_RATE_SELL,
        stamp_tax_rate=0.0 if side == "buy" else _stamp_tax_rate(as_of),
        transfer_rate=cfg.TCA_TRANSFER_RATE_BUY if side == "buy" else cfg.TCA_TRANSFER_RATE_SELL,
        exchange_rate=cfg.TCA_EXCHANGE_RATE_BUY if side == "buy" else cfg.TCA_EXCHANGE_RATE_SELL,
    )
    spread = spread_cost(notional=notional, method=cfg.TCA_SPREAD_METHOD, high=high, low=low, reference_price=price)
    impact = market_impact_cost(notional=notional, adv_notional=adv_notional, sigma=sigma, impact_coefficient=cfg.TCA_IMPACT_COEFFICIENT)
    components = {"explicit_fee": explicit, "spread": spread, "market_impact": impact}
    component_costs = {name: float(value.get("cost") or 0.0) for name, value in components.items() if value.get("status") == "ok"}
    total = sum(component_costs.values())
    missing = [name for name, value in components.items() if value.get("status") != "ok"]
    market_rate = sum(float(components[name].get("rate") or 0.0) for name in ("spread", "market_impact") if components[name].get("status") == "ok")
    return {
        "mode": "componentized",
        "status": "ok" if not missing else "partial" if total > 0 else "insufficient",
        "as_of": as_of.isoformat(),
        "side": side,
        "notional": float(notional),
        "cost": total,
        "rate": safe_rate(total, float(notional)),
        "price_adjustment_rate": market_rate,
        "components": components,
        "component_costs": component_costs,
        "missing_components": missing,
        "estimated": True,
        "confidence": "low",
    }


def _stamp_tax_rate(as_of: date) -> float:
    return cfg.TCA_STAMP_TAX_RATE_SELL_AFTER_20230828 if as_of >= cfg.TCA_STAMP_TAX_CHANGE_DATE else cfg.TCA_STAMP_TAX_RATE_SELL_BEFORE_20230828
