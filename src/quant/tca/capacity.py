"""Pure ADV participation and portfolio capacity math."""

from __future__ import annotations

from typing import Any, Sequence

from src.quant.tca.common import insufficient, number, quantile as _quantile


def single_stock_capacity(
    *,
    adv_notional: float | int | None,
    participation_cap: float | int | None,
    execution_days: int | float = 1,
) -> dict[str, Any]:
    adv = number(adv_notional, minimum=0.0, strict=True)
    cap = number(participation_cap, minimum=0.0, maximum=1.0, strict=True)
    days = number(execution_days, minimum=0.0, strict=True)
    reasons = []
    if adv is None:
        reasons.append("invalid_adv_notional")
    if cap is None:
        reasons.append("invalid_participation_cap")
    if days is None:
        reasons.append("invalid_execution_days")
    if reasons:
        return insufficient("capacity", *reasons)
    return {
        "component": "capacity",
        "status": "ok",
        "max_trade_notional": float(adv) * float(cap) * float(days),
        "adv_notional": float(adv),
        "participation_cap": float(cap),
        "execution_days": float(days),
    }


def portfolio_capacity(
    *,
    delta_weights: Sequence[float | int | None],
    adv_notional: Sequence[float | int | None],
    participation_cap: float | int | None,
    symbols: Sequence[str] | None = None,
    execution_days: int | float = 1,
    quantile: float = 0.05,
) -> dict[str, Any]:
    """Estimate AUM capacity from per-name ADV and target trade weights."""

    if len(delta_weights) != len(adv_notional):
        raise ValueError("delta_weights and adv_notional length mismatch")
    names = list(symbols) if symbols is not None else [f"asset_{idx}" for idx in range(len(delta_weights))]
    if len(names) != len(delta_weights):
        raise ValueError("symbols length must match delta_weights")
    cap = number(participation_cap, minimum=0.0, maximum=1.0, strict=True)
    days = number(execution_days, minimum=0.0, strict=True)
    q = number(quantile, minimum=0.0, maximum=1.0)
    if cap is None or days is None or q is None:
        return insufficient("portfolio_capacity", "invalid_participation_cap_or_days_or_quantile")
    per_asset: list[dict[str, Any]] = []
    insufficient_rows: list[dict[str, str]] = []
    for symbol, raw_delta, raw_adv in zip(names, delta_weights, adv_notional, strict=True):
        delta = number(raw_delta)
        if delta is None:
            insufficient_rows.append({"symbol": symbol, "reason": "invalid_delta_weight"})
            continue
        trade_weight = abs(float(delta))
        if trade_weight == 0.0:
            continue
        adv = number(raw_adv, minimum=0.0, strict=True)
        if adv is None:
            insufficient_rows.append({"symbol": symbol, "reason": "invalid_adv_notional"})
            continue
        capacity = float(cap) * float(days) * float(adv) / trade_weight
        per_asset.append({"symbol": symbol, "delta_weight": float(delta), "adv_notional": float(adv), "aum_capacity": capacity})
    per_asset.sort(key=lambda row: row["aum_capacity"])
    values = [row["aum_capacity"] for row in per_asset]
    status = "ok" if not insufficient_rows else "partial" if values else "insufficient"
    return {
        "component": "portfolio_capacity",
        "status": status,
        "capacity_min": values[0] if values else None,
        "capacity_quantile": _quantile(values, float(q)) if values else None,
        "quantile": float(q),
        "bottleneck": per_asset[0] if per_asset else None,
        "per_asset": per_asset,
        "insufficient": insufficient_rows,
        "participation_cap": float(cap),
        "execution_days": float(days),
    }
