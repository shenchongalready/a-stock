from __future__ import annotations

from src.services.research_portfolio.common import *  # noqa: F403
from src.services.research_portfolio.queries import get_research_portfolio

def compare_to_account(
    user_id: int,
    portfolio_id: int,
    *,
    account_id: int | None = None,
    realtime: bool = True,
) -> dict[str, Any]:
    portfolio = get_research_portfolio(user_id, portfolio_id)
    overview = account_workspace_service.account_overview(user_id, account_id, realtime=realtime)
    total_assets = _decimal(overview["total_assets"])
    constraints = _portfolio_constraints(portfolio)
    actual_by_code = {str(row["ts_code"]): row for row in overview["positions"]}
    target_by_code = {str(row["ts_code"]): row for row in portfolio["positions"]}
    metadata_by_code = _stock_metadata_by_code(sorted(set(actual_by_code) | set(target_by_code)))
    rows: list[dict[str, Any]] = []
    for ts_code in sorted(set(actual_by_code) | set(target_by_code)):
        actual = actual_by_code.get(ts_code, {})
        target = target_by_code.get(ts_code, {})
        metadata = metadata_by_code.get(ts_code, {})
        actual_value = _decimal(actual.get("market_value"))
        actual_weight = actual_value / total_assets if total_assets else ZERO
        raw_target_weight = _decimal(target.get("target_weight"))
        reference_price = _decimal(actual.get("latest_price")) or _decimal(target.get("snapshot_price"))
        rows.append(
            {
                "ts_code": ts_code,
                "stock_name": target.get("stock_name") or actual.get("stock_name"),
                "industry": actual.get("industry") or metadata.get("industry"),
                "reference_price": reference_price,
                "price_source": actual.get("price_source") or target.get("source"),
                "actual_weight": actual_weight,
                "target_weight": raw_target_weight,
                "raw_target_weight": raw_target_weight,
                "weight_diff": raw_target_weight - actual_weight,
                "actual_market_value": actual_value,
                "target_market_value": total_assets * raw_target_weight,
                "trade_amount": total_assets * raw_target_weight - actual_value,
                "action": "HOLD",
                "trade_filtered_by_min_amount": False,
            }
        )
    normalization = _normalize_target_rows(rows, constraints)
    for row in rows:
        target_value = total_assets * _decimal(row["target_weight"])
        trade_amount = target_value - _decimal(row["actual_market_value"])
        row.update(
            {
                "target_market_value": target_value,
                "weight_diff": _decimal(row["target_weight"]) - _decimal(row["actual_weight"]),
                "trade_amount": trade_amount,
                **_rebalance_action(
                    trade_amount,
                    total_assets,
                    min_trade_amount=constraints["min_trade_amount"],
                ),
            }
        )
    abs_weight_gap = sum((abs(_decimal(row["weight_diff"])) for row in rows), ZERO)
    return {
        "portfolio": portfolio,
        "account_scope": overview["scope"],
        "account_id": account_id,
        "total_assets": total_assets,
        "rows": sorted(rows, key=lambda row: abs(_decimal(row["weight_diff"])), reverse=True),
        "summary": {
            "position_count": len(rows),
            "target_weight_sum": sum((_decimal(row.get("target_weight")) for row in rows), ZERO),
            "raw_target_weight_sum": normalization["raw_target_weight_sum"],
            "expected_weight_sum": normalization["expected_weight_sum"],
            "target_weights_normalized": normalization["normalized"],
            "abs_weight_gap": abs_weight_gap,
            "turnover_needed": sum((abs(_decimal(row["trade_amount"])) for row in rows), ZERO),
        },
        "constraint_warnings": _constraint_warnings(
            portfolio=portfolio,
            rows=rows,
            total_assets=total_assets,
            normalization=normalization,
        ),
    }

def _rebalance_action(
    trade_amount: Decimal,
    total_assets: Decimal,
    *,
    min_trade_amount: Decimal = ZERO,
) -> dict[str, Any]:
    base_threshold = max(total_assets * Decimal("0.002"), Decimal("100"))
    threshold = max(base_threshold, min_trade_amount)
    if trade_amount > threshold:
        return {"action": "BUY", "trade_filtered_by_min_amount": False}
    if trade_amount < -threshold:
        return {"action": "SELL", "trade_filtered_by_min_amount": False}
    return {
        "action": "HOLD",
        "trade_filtered_by_min_amount": abs(trade_amount) > base_threshold and min_trade_amount > base_threshold,
    }

def _suggestion_target_weight(suggestion: dict[str, Any], mode: str) -> Decimal:
    low = _decimal(suggestion.get("target_weight_low"))
    high = _decimal(suggestion.get("target_weight_high"))
    if mode == "LOW":
        return low
    if mode in {"MID", "MIDDLE"}:
        return (low + high) / Decimal("2")
    return high

def _portfolio_constraints(portfolio: dict[str, Any]) -> dict[str, Any]:
    raw = portfolio.get("constraints") or {}
    if not isinstance(raw, dict):
        raw = {}
    return {
        "cash_ratio_target": max(ZERO, min(Decimal("1"), _decimal(raw.get("cash_ratio_target")))),
        "max_single_weight": max(ZERO, _decimal(raw.get("max_single_weight"))),
        "max_industry_weight": max(ZERO, _decimal(raw.get("max_industry_weight"))),
        "max_drawdown_budget": max(ZERO, _decimal(raw.get("max_drawdown_budget"))),
        "max_volatility": max(ZERO, _decimal(raw.get("max_volatility"))),
        "min_trade_amount": max(ZERO, _decimal(raw.get("min_trade_amount"))),
        "auto_normalize_targets": raw.get("auto_normalize_targets") is not False,
    }

def _stock_metadata_by_code(ts_codes: list[str]) -> dict[str, dict[str, Any]]:
    if not ts_codes:
        return {}
    rows = fetch_all(
        """
        SELECT ts_code, industry, sw_industry_l1
        FROM stock_metadata
        WHERE ts_code = ANY(:ts_codes)
        """,
        {"ts_codes": ts_codes},
    )
    return {str(row["ts_code"]): dict(row) for row in rows}

def _normalize_target_rows(rows: list[dict[str, Any]], constraints: dict[str, Any]) -> dict[str, Any]:
    raw_sum = sum((_decimal(row.get("raw_target_weight")) for row in rows), ZERO)
    expected = max(ZERO, Decimal("1") - _decimal(constraints.get("cash_ratio_target")))
    normalized = False
    scale = Decimal("1")
    if constraints.get("auto_normalize_targets") and raw_sum > 0 and abs(raw_sum - expected) > Decimal("0.0001"):
        scale = expected / raw_sum
        normalized = True
        for row in rows:
            row["target_weight"] = _decimal(row.get("raw_target_weight")) * scale
    return {
        "normalized": normalized,
        "scale": scale,
        "raw_target_weight_sum": raw_sum,
        "expected_weight_sum": expected,
    }

def _constraint_warnings(
    *,
    portfolio: dict[str, Any],
    rows: list[dict[str, Any]],
    total_assets: Decimal,
    normalization: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    constraints = _portfolio_constraints(portfolio)
    warnings: list[dict[str, Any]] = []
    target_sum = sum((_decimal(row["target_weight"]) for row in rows), ZERO)
    expected_sum = max(ZERO, Decimal("1") - _decimal(constraints.get("cash_ratio_target")))
    if normalization and normalization.get("normalized"):
        warnings.append(
            {
                "type": "target_weight_normalized",
                "message": "目标股票权重已按现金目标自动归一",
                "raw_target_weight_sum": normalization.get("raw_target_weight_sum"),
                "expected_weight_sum": normalization.get("expected_weight_sum"),
                "scale": normalization.get("scale"),
            }
        )
    elif abs(target_sum - expected_sum) > Decimal("0.0001"):
        warnings.append(
            {
                "type": "target_weight_sum",
                "message": "目标股票权重合计与现金目标不匹配",
                "target_weight_sum": target_sum,
                "expected_weight_sum": expected_sum,
            }
        )

    max_single = _decimal(constraints.get("max_single_weight"))
    if max_single > 0:
        for row in rows:
            if _decimal(row["target_weight"]) > max_single:
                warnings.append(
                    {
                        "type": "single_weight_limit",
                        "message": "单票目标权重超过上限",
                        "ts_code": row["ts_code"],
                        "target_weight": row["target_weight"],
                        "limit": max_single,
                    }
                )

    max_industry = _decimal(constraints.get("max_industry_weight"))
    if max_industry > 0:
        industry_weights: dict[str, Decimal] = {}
        for row in rows:
            industry = str(row.get("industry") or "UNKNOWN")
            if industry == "UNKNOWN":
                continue
            industry_weights[industry] = industry_weights.get(industry, ZERO) + _decimal(row.get("target_weight"))
        for industry, weight in sorted(industry_weights.items(), key=lambda item: item[1], reverse=True):
            if weight > max_industry:
                warnings.append(
                    {
                        "type": "industry_weight_limit",
                        "message": "行业目标权重超过上限",
                        "industry": industry,
                        "target_weight": weight,
                        "limit": max_industry,
                    }
                )

    min_trade = _decimal(constraints.get("min_trade_amount"))
    if min_trade > 0 and total_assets > 0:
        small_actions = [
            row["ts_code"]
            for row in rows
            if row.get("trade_filtered_by_min_amount")
        ]
        if small_actions:
            warnings.append(
                {
                    "type": "min_trade_amount_filtered",
                    "message": "部分调仓金额低于最小交易金额，已转为保持",
                    "count": len(small_actions),
                    "sample": small_actions[:10],
                    "limit": min_trade,
                }
            )
    return warnings

__all__ = ['compare_to_account', '_rebalance_action', '_suggestion_target_weight', '_portfolio_constraints', '_stock_metadata_by_code', '_normalize_target_rows', '_constraint_warnings']
