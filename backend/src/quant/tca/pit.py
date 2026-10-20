"""PIT liquidity adapter for transaction-cost estimates."""

from __future__ import annotations

import statistics
from datetime import date
from typing import Any, Mapping, Sequence

from src.config import tca_config as cfg
from src.infrastructure.postgres import fetch_all
from src.quant.tca.capacity import portfolio_capacity, single_stock_capacity
from src.quant.tca.cost import explicit_fee_components, market_impact_cost, participation_rate, spread_cost
from src.services.market.tradable_universe_service import tradable_statuses
from src.utils.coercion import to_float
from src.utils.dates import flexible_date_value
from src.utils.market_units import amount_to_yuan


def build_tca_liquidity_snapshot(
    *,
    as_of: date,
    target_weights: Mapping[str, float] | Sequence[Mapping[str, Any]],
    previous_weights: Mapping[str, float] | Sequence[Mapping[str, Any]],
    aum: float,
    universe: Sequence[str] | None = None,
    spread_method: str | None = None,
) -> dict[str, Any]:
    """Build per-symbol PIT liquidity features and TCA kernel components."""

    codes = _universe(universe, target_weights, previous_weights)
    if not codes:
        return _empty_snapshot(as_of, aum, spread_method or cfg.TCA_SPREAD_METHOD)
    target = _weight_map(target_weights)
    previous = _weight_map(previous_weights)
    market_rows = _market_rows(codes, as_of=as_of, max_rows=max(cfg.TCA_ADV_WINDOW_DAYS, cfg.TCA_VOL_WINDOW_DAYS + 1))
    by_code = _group_market_rows(market_rows, as_of=as_of)
    tradable = {str(row.get("ts_code") or "").upper(): dict(row) for row in tradable_statuses(codes, as_of_date=as_of)}
    method = spread_method or cfg.TCA_SPREAD_METHOD
    rows = [
        _row_for_code(
            code,
            as_of=as_of,
            aum=float(aum),
            target_weight=target.get(code, 0.0),
            previous_weight=previous.get(code, 0.0),
            market_rows=by_code.get(code, []),
            tradable=tradable.get(code),
            spread_method=method,
        )
        for code in codes
    ]
    return {
        "as_of": as_of.isoformat(),
        "aum": float(aum),
        "rows": rows,
        "portfolio_capacity": portfolio_capacity(
            delta_weights=[row["delta_weight"] for row in rows],
            adv_notional=[row["liquidity"].get("adv_notional") for row in rows],
            participation_cap=cfg.TCA_PARTICIPATION_CAP,
            symbols=[row["ts_code"] for row in rows],
            execution_days=cfg.TCA_EXECUTION_DAYS,
            quantile=cfg.TCA_CAPACITY_QUANTILE,
        ),
        "settings": _settings_snapshot(method),
        "provenance": {
            "pit": "quotes/tradable status filtered to <= as_of",
            "adv_source": "ts_daily_quotes.amount (Tushare 千元→CNY)",
            "volatility_source": "qfq close returns from ts_daily_quotes + ts_adj_factors",
        },
    }


def fee_rates_for_date(as_of: date, side: str) -> dict[str, float | str]:
    """Return governed explicit fee rates, selecting stamp duty by date."""

    side_key = str(side or "").lower()
    if side_key not in {"buy", "sell"}:
        raise ValueError("side must be buy or sell")
    return {
        "side": side_key,
        "commission_rate": cfg.TCA_COMMISSION_RATE_BUY if side_key == "buy" else cfg.TCA_COMMISSION_RATE_SELL,
        "stamp_tax_rate": 0.0
        if side_key == "buy"
        else (
            cfg.TCA_STAMP_TAX_RATE_SELL_AFTER_20230828
            if as_of >= cfg.TCA_STAMP_TAX_CHANGE_DATE
            else cfg.TCA_STAMP_TAX_RATE_SELL_BEFORE_20230828
        ),
        "transfer_rate": cfg.TCA_TRANSFER_RATE_BUY if side_key == "buy" else cfg.TCA_TRANSFER_RATE_SELL,
        "exchange_rate": cfg.TCA_EXCHANGE_RATE_BUY if side_key == "buy" else cfg.TCA_EXCHANGE_RATE_SELL,
        "stamp_tax_cutover": cfg.TCA_STAMP_TAX_CHANGE_DATE.isoformat(),
    }


def _market_rows(codes: list[str], *, as_of: date, max_rows: int) -> list[dict[str, Any]]:
    return fetch_all(
        """
        WITH requested AS (
            SELECT UNNEST(CAST(:ts_codes AS text[])) AS ts_code
        ),
        ranked AS (
            SELECT q.ts_code, q.trade_date, q.high, q.low, q.close, q.amount,
                   af.adj_factor,
                   ROW_NUMBER() OVER (PARTITION BY q.ts_code ORDER BY q.trade_date DESC) AS rn
            FROM ts_daily_quotes q
            JOIN requested r ON r.ts_code = q.ts_code
            LEFT JOIN ts_adj_factors af ON af.ts_code = q.ts_code AND af.trade_date = q.trade_date
            WHERE q.trade_date <= :as_of
        )
        SELECT ts_code, trade_date, high, low, close, amount, adj_factor
        FROM ranked
        WHERE rn <= :max_rows
        ORDER BY ts_code, trade_date
        """,
        {"ts_codes": codes, "as_of": as_of, "max_rows": int(max_rows)},
    )


def _row_for_code(
    code: str,
    *,
    as_of: date,
    aum: float,
    target_weight: float,
    previous_weight: float,
    market_rows: list[dict[str, Any]],
    tradable: dict[str, Any] | None,
    spread_method: str,
) -> dict[str, Any]:
    delta_weight = float(target_weight) - float(previous_weight)
    side = "buy" if delta_weight > 0 else "sell" if delta_weight < 0 else "hold"
    notional = abs(delta_weight) * float(aum)
    liquidity = _liquidity_features(market_rows)
    reasons = _quality_reasons(liquidity, tradable)
    rates = fee_rates_for_date(as_of, side if side != "hold" else "buy")
    components = _components(side, notional, liquidity, rates, spread_method)
    return {
        "ts_code": code,
        "target_weight": float(target_weight),
        "previous_weight": float(previous_weight),
        "delta_weight": delta_weight,
        "side": side,
        "trade_notional": notional,
        "status": "ok" if not reasons else "insufficient",
        "data_quality": {"status": "ok" if not reasons else "insufficient", "reasons": reasons},
        "liquidity": liquidity,
        "tradable": tradable or {},
        "fee_rates": rates,
        "components": components,
    }


def _components(side: str, notional: float, liquidity: dict[str, Any], rates: dict[str, Any], spread_method: str) -> dict[str, Any]:
    if side == "hold" or notional == 0:
        return {}
    return {
        "explicit_fee": explicit_fee_components(
            notional=notional,
            side=side,
            commission_rate=rates["commission_rate"],
            stamp_tax_rate=rates["stamp_tax_rate"],
            transfer_rate=rates["transfer_rate"],
            exchange_rate=rates["exchange_rate"],
        ),
        "spread": spread_cost(
            notional=notional,
            method=spread_method,
            high=liquidity.get("latest_high"),
            low=liquidity.get("latest_low"),
            reference_price=liquidity.get("latest_close"),
        ),
        "participation": participation_rate(order_notional=notional, adv_notional=liquidity.get("adv_notional")),
        "market_impact": market_impact_cost(
            notional=notional,
            adv_notional=liquidity.get("adv_notional"),
            sigma=liquidity.get("sigma"),
            impact_coefficient=cfg.TCA_IMPACT_COEFFICIENT,
        ),
        "capacity": single_stock_capacity(
            adv_notional=liquidity.get("adv_notional"),
            participation_cap=cfg.TCA_PARTICIPATION_CAP,
            execution_days=cfg.TCA_EXECUTION_DAYS,
        ),
    }


def _liquidity_features(rows: list[dict[str, Any]]) -> dict[str, Any]:
    latest = rows[-1] if rows else {}
    amounts = [
        float(amount_to_yuan(value, market="equity_cn"))
        for row in rows[-cfg.TCA_ADV_WINDOW_DAYS :]
        for value in [to_float(row.get("amount"))]
        if value is not None
    ]
    returns = _qfq_returns(rows)[-cfg.TCA_VOL_WINDOW_DAYS :]
    adv = sum(amounts) / len(amounts) if len(amounts) >= cfg.TCA_ADV_WINDOW_DAYS else None
    sigma = statistics.stdev(returns) if len(returns) >= cfg.TCA_VOL_WINDOW_DAYS and len(returns) >= 2 else None
    return {
        "latest_trade_date": _date_string(latest.get("trade_date")),
        "latest_high": to_float(latest.get("high")),
        "latest_low": to_float(latest.get("low")),
        "latest_close": to_float(latest.get("close")),
        "adv_notional": adv,
        "adv_window_days": cfg.TCA_ADV_WINDOW_DAYS,
        "adv_observations": len(amounts),
        "sigma": sigma,
        "vol_window_days": cfg.TCA_VOL_WINDOW_DAYS,
        "return_observations": len(returns),
    }


def _qfq_returns(rows: list[dict[str, Any]]) -> list[float]:
    returns: list[float] = []
    previous: float | None = None
    for row in rows:
        close = to_float(row.get("close"))
        adj = to_float(row.get("adj_factor"))
        current = close * adj if close is not None and adj is not None and close > 0 and adj > 0 else None
        if current is not None and previous is not None and previous > 0:
            returns.append(current / previous - 1.0)
        if current is not None:
            previous = current
    return returns


def _quality_reasons(liquidity: dict[str, Any], tradable: dict[str, Any] | None) -> list[str]:
    reasons: list[str] = []
    if liquidity.get("adv_notional") is None:
        reasons.append("insufficient_adv")
    if liquidity.get("sigma") is None:
        reasons.append("insufficient_sigma")
    if not tradable:
        reasons.append("missing_tradable_status")
    elif tradable.get("is_tradable") is not True:
        reasons.extend(str(item) for item in tradable.get("reasons") or ["not_tradable"])
    return reasons


def _group_market_rows(rows: list[dict[str, Any]], *, as_of: date) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        trade_date = flexible_date_value(row.get("trade_date"))
        if trade_date is None or trade_date > as_of:
            continue
        code = str(row.get("ts_code") or "").upper()
        if code:
            grouped.setdefault(code, []).append(dict(row))
    return grouped


def _universe(universe: Sequence[str] | None, target: Any, previous: Any) -> list[str]:
    values = list(universe or []) + list(_weight_map(target)) + list(_weight_map(previous))
    return list(dict.fromkeys(str(value).upper() for value in values if str(value or "").strip()))


def _weight_map(values: Mapping[str, float] | Sequence[Mapping[str, Any]]) -> dict[str, float]:
    if isinstance(values, Mapping):
        return {str(key).upper(): float(value or 0.0) for key, value in values.items()}
    out: dict[str, float] = {}
    for item in values or []:
        code = str(item.get("ts_code") or item.get("symbol") or "").upper()
        if code:
            out[code] = float(item.get("weight") or 0.0)
    return out


def _settings_snapshot(spread_method: str) -> dict[str, Any]:
    return {
        "adv_window_days": cfg.TCA_ADV_WINDOW_DAYS,
        "vol_window_days": cfg.TCA_VOL_WINDOW_DAYS,
        "spread_method": spread_method,
        "impact_coefficient": cfg.TCA_IMPACT_COEFFICIENT,
        "impact_coefficient_status": "research_prior",
        "participation_cap": cfg.TCA_PARTICIPATION_CAP,
        "capacity_quantile": cfg.TCA_CAPACITY_QUANTILE,
        "execution_days": cfg.TCA_EXECUTION_DAYS,
    }


def _empty_snapshot(as_of: date, aum: float, spread_method: str) -> dict[str, Any]:
    return {"as_of": as_of.isoformat(), "aum": float(aum), "rows": [], "portfolio_capacity": {}, "settings": _settings_snapshot(spread_method)}


def _date_string(value: Any) -> str | None:
    parsed = flexible_date_value(value)
    return parsed.isoformat() if parsed else None
