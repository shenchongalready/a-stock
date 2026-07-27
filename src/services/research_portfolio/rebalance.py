from __future__ import annotations

from src.services.research_portfolio.common import *  # noqa: F403
from src.services.research_portfolio.comparison import compare_to_account

def generate_rebalance_draft(
    user_id: int,
    portfolio_id: int,
    *,
    account_id: int | None = None,
    realtime: bool = True,
    lot_size: int = 100,
) -> dict[str, Any]:
    compare = compare_to_account(user_id, portfolio_id, account_id=account_id, realtime=realtime)
    orders: list[dict[str, Any]] = []
    buy_amount = ZERO
    sell_amount = ZERO
    for row in compare["rows"]:
        trade_amount = _decimal(row.get("trade_amount"))
        action = row.get("action")
        if action not in {"BUY", "SELL"}:
            continue
        reference_price = _decimal(row.get("reference_price"))
        raw_quantity = abs(trade_amount) / reference_price if reference_price > 0 else ZERO
        rounded_quantity = _round_lot(raw_quantity, lot_size=lot_size)
        estimated_amount = rounded_quantity * reference_price
        if action == "BUY":
            buy_amount += estimated_amount
        else:
            sell_amount += estimated_amount
        orders.append(
            {
                "ts_code": row.get("ts_code"),
                "stock_name": row.get("stock_name"),
                "action": action,
                "action_label": "买入" if action == "BUY" else "卖出",
                "reference_price": reference_price,
                "price_source": row.get("price_source"),
                "raw_trade_amount": trade_amount,
                "estimated_amount": estimated_amount,
                "raw_quantity": raw_quantity,
                "suggested_quantity": rounded_quantity,
                "lot_size": lot_size,
                "actual_weight": row.get("actual_weight"),
                "target_weight": row.get("target_weight"),
                "weight_diff": row.get("weight_diff"),
                "tradable": reference_price > 0 and rounded_quantity > 0,
                "note": _rebalance_order_note(row, reference_price, rounded_quantity),
            }
        )
    overview = account_workspace_service.account_overview(user_id, account_id, realtime=realtime)
    cash_balance = _decimal(overview.get("cash_balance"))
    cash_after = cash_balance + sell_amount - buy_amount
    return {
        "portfolio": compare["portfolio"],
        "account_scope": compare["account_scope"],
        "account_id": account_id,
        "generated_from": "research_portfolio_compare",
        "summary": {
            "order_count": len(orders),
            "buy_count": sum(1 for row in orders if row["action"] == "BUY"),
            "sell_count": sum(1 for row in orders if row["action"] == "SELL"),
            "buy_amount": buy_amount,
            "sell_amount": sell_amount,
            "net_cash_needed": buy_amount - sell_amount,
            "cash_balance": cash_balance,
            "cash_after_draft": cash_after,
            "cash_sufficient": cash_after >= 0,
            "turnover_needed": compare["summary"]["turnover_needed"],
            "lot_size": lot_size,
        },
        "orders": sorted(orders, key=lambda row: abs(_decimal(row["estimated_amount"])), reverse=True),
        "constraint_warnings": compare["constraint_warnings"],
        "disclaimer": "调仓草案仅用于投研推演，不会写入真实交易流水。",
    }

def _round_lot(quantity: Decimal, *, lot_size: int) -> Decimal:
    if lot_size <= 1:
        return quantity.quantize(Decimal("1"))
    lots = int(quantity // Decimal(lot_size))
    return Decimal(lots * lot_size)

def _rebalance_order_note(row: dict[str, Any], reference_price: Decimal, rounded_quantity: Decimal) -> str:
    if reference_price <= 0:
        return "缺少可用参考价，无法估算股数"
    if rounded_quantity <= 0:
        return "按一手取整后不足最小交易单位"
    if row.get("trade_filtered_by_min_amount"):
        return "低于最小调仓金额，已被过滤"
    return "按目标权重偏离生成"

__all__ = ['generate_rebalance_draft', '_round_lot', '_rebalance_order_note']
