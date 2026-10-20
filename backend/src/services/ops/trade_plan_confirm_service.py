"""K-6 确认执行·仅模拟(CONTRACT-FINAL K-6·FE-HANDOFF-042·2026-07-10)。

★安全红线(焊后端·命门):本终端投研非券商、无 broker 集成——**本模块不实现任何真实
下单分支(零 execute 路径)**;`execute` 真值即 ValueError(路由转 400),响应恒
`simulated: true`。真实成交走用户券商侧 + 既有 `POST /trade-plans/{id}/link-trade`。

响应四组(契约 K-6):A 结果标记(simulated/verdict 聚合)· B checks[](含账户容量)·
C 标的展示上下文(行情弱降级)· D preview(纯读预估)。可交易性、账户存在性、
现金与 T+1 可卖量是硬事实，未知或不足均 fail-closed。
摸底结论(2026-07-10):est_fees=有(backtest_service 费率模型·佣金 0.0003 双向+印花税
0.0005 卖出·现行 2023-08-28 后率);risk_control=有(position_sizing 默认单票上限 0.20);
symbol_tradable=有(tradable_universe 五口径:上市态/ST/次新/停牌/低流动)。
"""
from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

from src.services.ops.decision_journal_service import get_trade_plan
from src.services.stock.backtest_service import COMMISSION_RATE, STAMP_TAX_RATE

logger = logging.getLogger(__name__)

# 风控参考(同 position_sizing_service.suggest 默认 max_single_weight·投研建议非硬限 → warn 不 fail)
RISK_MAX_SINGLE_WEIGHT = 0.20
# 委托价 vs 现价偏离告警阈(挂远单可疑但非致命 → warn)
PRICE_DEVIATION_WARN = 0.10
# A 股一手 100 股(按 position_pct 估股数时取整手)
LOT_SIZE = 100
ENTRY_DIRECTIONS = frozenset({"BUY", "ADD"})
EXIT_DIRECTIONS = frozenset({"SELL", "REDUCE"})
VALID_DIRECTIONS = ENTRY_DIRECTIONS | EXIT_DIRECTIONS


def confirm_trade_plan_simulation(user_id: int, plan_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    """唯一入口:纯模拟校验+预估。execute 真值 → ValueError(400);永不触达任何下单通道。"""
    if payload.get("execute"):
        # ★红线:显式拒绝——不存在「execute 分支」可走
        raise ValueError("execute is not supported: this terminal is research-only and never places real orders")

    plan = get_trade_plan(int(user_id), int(plan_id))  # LookupError → 404(路由转)

    direction = str(plan.get("direction") or "").upper()
    ts_code = str(plan.get("ts_code") or "").upper()
    price = _preferred_dec(payload.get("price"), plan.get("plan_price"))
    stop = _preferred_dec(payload.get("stop_loss_price"), plan.get("stop_loss_price"))
    target = _preferred_dec(payload.get("take_profit_price"), plan.get("take_profit_price"))

    context = _symbol_context(ts_code)
    checks: list[dict[str, Any]] = []
    checks.append(_check_plan_completeness(direction=direction, price=price, stop=stop, target=target))
    checks.append(_check_symbol_tradable(ts_code, direction=direction))
    price_check = _check_price_sanity(
        direction=direction, price=price, stop=stop, target=target, last_price=context.get("last_price")
    )
    if price_check is not None:
        checks.append(price_check)

    overview, positions, account_read_ok = _read_account_inputs(
        user_id=user_id,
        account_id=plan.get("account_id"),
    )
    preview = _build_preview(
        plan=plan,
        direction=direction,
        price=_positive_or_none(price),
        stop=_positive_or_none(stop),
        target=_positive_or_none(target),
        overview=overview,
        ts_code=ts_code,
    )
    risk_check = _check_risk_control(preview)
    if risk_check is not None:
        checks.append(risk_check)
    checks.append(
        _check_account_capacity(
            direction=direction,
            account_id=plan.get("account_id"),
            overview=overview,
            positions=positions,
            account_read_ok=account_read_ok,
            ts_code=ts_code,
            preview=preview,
        )
    )

    return {
        "simulated": True,  # ★恒 true(红线回显)
        "verdict": _verdict(checks),
        "checks": checks,
        "context": context,
        "preview": preview,
        "plan_id": int(plan_id),
    }


def _verdict(checks: list[dict[str, Any]]) -> str:
    statuses = {str(check.get("status")) for check in checks}
    if "fail" in statuses:
        return "block"
    if "warn" in statuses:
        return "warn"
    return "ok"


def _check_plan_completeness(*, direction: str, price, stop, target) -> dict[str, Any]:
    missing = [label for label, value in (("委托价", price), ("止损价", stop), ("目标价", target)) if value is None]
    if direction not in VALID_DIRECTIONS:
        return {"key": "plan_completeness", "label": "计划完整性", "status": "fail",
                "message": f"方向缺失或非法({direction or '空'})"}
    non_positive = [
        label
        for label, value in (("委托价", price), ("止损价", stop), ("目标价", target))
        if value is not None and value <= 0
    ]
    if non_positive:
        return {"key": "plan_completeness", "label": "计划完整性", "status": "fail",
                "message": f"{'/'.join(non_positive)}必须为正数"}
    if price is None:
        return {"key": "plan_completeness", "label": "计划完整性", "status": "fail",
                "message": "委托价缺失(计划与请求均未给·预估全线不可算)"}
    if missing:
        return {"key": "plan_completeness", "label": "计划完整性", "status": "warn",
                "message": f"缺 {'/'.join(missing)}(可确认但风控预估不全)"}
    return {"key": "plan_completeness", "label": "计划完整性", "status": "pass", "message": "委托价/止损/目标齐全·方向明确"}


def _check_symbol_tradable(ts_code: str, *, direction: str) -> dict[str, Any]:
    try:
        from src.services.market.tradable_universe_service import tradable_snapshot

        snapshot = tradable_snapshot(ts_code)
    except Exception:  # noqa: BLE001 - 硬事实不可用必须 fail-closed
        logger.warning("tradable snapshot unavailable ts_code=%s", ts_code, exc_info=True)
        return {"key": "symbol_tradable", "label": "标的可交易", "status": "fail",
                "message": "可交易性服务不可用，无法确认本次方向"}
    if not isinstance(snapshot, dict) or not snapshot:
        return {"key": "symbol_tradable", "label": "标的可交易", "status": "fail",
                "message": "可交易性结果缺失，无法确认本次方向"}
    reasons = [str(item) for item in (snapshot.get("reasons") or [])]
    if snapshot.get("is_tradable") is not True:
        return {"key": "symbol_tradable", "label": "标的可交易", "status": "fail",
                "message": f"选股剔除口径命中:{'/'.join(reasons) or 'not_tradable'}"}
    if direction in ENTRY_DIRECTIONS:
        gate = snapshot.get("can_enter")
        gate_label = "买入/加仓"
    elif direction in EXIT_DIRECTIONS:
        gate = snapshot.get("can_exit")
        gate_label = "卖出/减仓"
    else:
        return {"key": "symbol_tradable", "label": "标的可交易", "status": "fail",
                "message": "计划方向非法，无法选择可交易性门"}
    if gate is not True:
        return {"key": "symbol_tradable", "label": "标的可交易", "status": "fail",
                "message": f"当前不允许{gate_label}（含对应方向封板情形）"}
    return {"key": "symbol_tradable", "label": "标的可交易", "status": "pass", "message": "通过选股剔除口径(非停牌/ST/退市/次新/低流动)"}


def _check_price_sanity(*, direction: str, price, stop, target, last_price) -> dict[str, Any] | None:
    if (
        price is None
        or price <= 0
        or direction not in VALID_DIRECTIONS
        or (stop is not None and stop <= 0)
        or (target is not None and target <= 0)
    ):
        return None  # 完整性 check 已 fail·本项不可算(弱约束:略)
    # 方向合理性:BUY/ADD 应 stop < price < target;SELL/REDUCE 应 target < price < stop
    if stop is not None and target is not None:
        ordered = (stop < price < target) if direction in ENTRY_DIRECTIONS else (target < price < stop)
        if not ordered:
            relation = "止损 < 委托价 < 目标" if direction in ENTRY_DIRECTIONS else "目标 < 委托价 < 止损"
            return {"key": "price_sanity", "label": "价格合理性", "status": "fail",
                    "message": f"价格关系自相矛盾(按 {direction} 应满足 {relation})"}
    if last_price:
        deviation = abs(float(price) / float(last_price) - 1.0)
        if deviation > PRICE_DEVIATION_WARN:
            return {"key": "price_sanity", "label": "价格合理性", "status": "warn",
                    "message": f"委托价偏离现价 {deviation:.1%}(> {PRICE_DEVIATION_WARN:.0%}·请确认非误输)"}
    return {"key": "price_sanity", "label": "价格合理性", "status": "pass", "message": "方向关系与现价偏离度正常"}


def _check_risk_control(preview: dict[str, Any]) -> dict[str, Any] | None:
    impact = preview.get("position_impact") or {}
    after_weight = impact.get("after_weight")
    if after_weight is None:
        return None  # 契约:后端算不出则略(无 account/净值·不造 pass)
    if float(after_weight) > RISK_MAX_SINGLE_WEIGHT:
        return {"key": "risk_control", "label": "持仓风控", "status": "warn",
                "message": f"执行后单票权重 {float(after_weight):.1%} 超参考上限 {RISK_MAX_SINGLE_WEIGHT:.0%}(position sizing 口径)"}
    return {"key": "risk_control", "label": "持仓风控", "status": "pass",
            "message": f"执行后单票权重 {float(after_weight):.1%} 在参考上限内"}


def _symbol_context(ts_code: str) -> dict[str, Any]:
    context: dict[str, Any] = {"ts_code": ts_code, "name": None, "last_price": None, "pct_chg": None}
    try:
        from src.services.providers.tencent_quote_service import fetch_realtime_quotes

        quotes = fetch_realtime_quotes([ts_code])
        quote = quotes[0] if quotes else None
        if quote is not None:
            row = quote if isinstance(quote, dict) else quote.__dict__
            context["name"] = row.get("name")
            context["last_price"] = row.get("price")
            context["pct_chg"] = row.get("pct_chg")
    except Exception:  # noqa: BLE001 - 弱约束:行情不可用返 null(前端渲「—」·不伪造)
        logger.warning("realtime quote unavailable ts_code=%s", ts_code, exc_info=True)
    if context["name"] is None:
        try:
            from src.services.stock.stock_metadata_service import get_stock_name

            context["name"] = get_stock_name(ts_code)
        except Exception:  # noqa: BLE001
            pass
    return context


def _read_account_inputs(
    *,
    user_id: int,
    account_id: Any,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]] | None, bool]:
    """Read each existing account projection at most once; never hides a hard-read failure."""
    if account_id is None:
        return None, None, False
    try:
        normalized_account_id = int(account_id)
    except (TypeError, ValueError):
        return None, None, False

    from src.services.account.account_workspace_service import account_overview, list_positions

    overview: dict[str, Any] | None = None
    positions: list[dict[str, Any]] | None = None
    overview_ok = False
    positions_ok = False
    try:
        overview = account_overview(int(user_id), normalized_account_id, realtime=False)
        overview_ok = isinstance(overview, dict)
    except Exception:  # noqa: BLE001 - account facts fail-closed in account_capacity
        logger.warning("account overview unavailable user=%s account=%s", user_id, account_id, exc_info=True)
    try:
        positions = list_positions(int(user_id), normalized_account_id, realtime=False)
        positions_ok = isinstance(positions, list)
    except Exception:  # noqa: BLE001 - T+1 availability is a hard fact
        logger.warning("account positions unavailable user=%s account=%s", user_id, account_id, exc_info=True)
    return overview, positions, overview_ok and positions_ok


def _check_account_capacity(
    *,
    direction: str,
    account_id: Any,
    overview: dict[str, Any] | None,
    positions: list[dict[str, Any]] | None,
    account_read_ok: bool,
    ts_code: str,
    preview: dict[str, Any],
) -> dict[str, Any]:
    base = {"key": "account_capacity", "label": "账户容量"}
    if account_id is None:
        return {**base, "status": "fail", "message": "计划未关联账户，无法确认资金或 T+1 可卖量"}
    if not account_read_ok or overview is None or positions is None:
        return {**base, "status": "fail", "message": "账户或持仓数据不可用，无法确认本次容量"}

    qty = _dec(preview.get("est_qty"))
    if qty is None or qty <= 0:
        return {**base, "status": "fail", "message": "计划数量无法估算，不能证明账户容量足够"}

    if direction in ENTRY_DIRECTIONS:
        cash = _dec(overview.get("cash_balance"))
        est_cost = _dec(preview.get("est_cost"))
        est_fees = _dec(preview.get("est_fees"))
        if cash is None or est_cost is None or est_fees is None:
            return {**base, "status": "fail", "message": "现金余额或预估占用缺失，无法确认买入容量"}
        required = est_cost + est_fees
        if cash < required:
            return {**base, "status": "fail",
                    "message": f"可用现金不足（需 {float(required):.2f}，可用 {float(cash):.2f}）"}
        return {**base, "status": "pass",
                "message": f"可用现金足额（需 {float(required):.2f}，可用 {float(cash):.2f}）"}

    if direction in EXIT_DIRECTIONS:
        matched = [row for row in positions if str(row.get("ts_code") or "").upper() == ts_code]
        available = Decimal("0")
        for row in matched:
            row_available = _dec(row.get("available_quantity"))
            if row_available is None:
                return {**base, "status": "fail",
                        "message": "T+1 可卖量缺失，不能以总持仓数量代替"}
            available += row_available
        if available < qty:
            return {**base, "status": "fail",
                    "message": f"T+1 可卖量不足（需 {float(qty):g}，可卖 {float(available):g}）"}
        return {**base, "status": "pass",
                "message": f"T+1 可卖量足额（需 {float(qty):g}，可卖 {float(available):g}）"}

    return {**base, "status": "fail", "message": "计划方向非法，无法证明账户容量"}


def _build_preview(
    *,
    plan: dict[str, Any],
    direction: str,
    price,
    stop,
    target,
    overview: dict[str, Any] | None,
    ts_code: str,
) -> dict[str, Any]:
    total_assets = _dec((overview or {}).get("total_assets"))
    est_qty = _estimate_qty(plan, price=price, total_assets=total_assets)
    est_cost = (est_qty * price) if (est_qty is not None and price is not None) else None
    est_fees = _estimate_fees(direction=direction, amount=est_cost)
    position_impact = _position_impact(
        direction=direction, est_cost=est_cost, est_fees=est_fees,
        overview=overview, total_assets=total_assets, ts_code=ts_code,
    )
    risk_reward = _risk_reward(direction=direction, price=price, stop=stop, target=target, qty=est_qty)
    return {
        "est_qty": _num(est_qty),
        "est_cost": _num(est_cost),
        "est_fees": _num(est_fees),
        "position_impact": position_impact,
        "risk_reward": risk_reward,
    }


def _estimate_qty(plan: dict[str, Any], *, price, total_assets) -> Decimal | None:
    shares = _dec(plan.get("position_shares"))
    if shares is not None and shares > 0:
        return shares
    pct = _dec(plan.get("position_pct"))
    if pct is not None and pct > 0 and price not in (None, 0) and total_assets not in (None, 0):
        raw = (total_assets * pct) / price
        lots = int(raw // LOT_SIZE)
        return Decimal(lots * LOT_SIZE) if lots > 0 else None
    return None  # 弱约束:估不出返 null(不造整手)


def _estimate_fees(*, direction: str, amount) -> Decimal | None:
    if amount is None:
        return None
    # 费率模型出处 = backtest_service(佣金双向 0.0003;印花税卖出 0.0005·现行 2023-08-28 后率);
    # 最低佣金(常见 5 元)本库无出处配置 → 不造(纯费率下估)
    fees = amount * Decimal(str(COMMISSION_RATE))
    if direction in EXIT_DIRECTIONS:
        fees += amount * Decimal(str(STAMP_TAX_RATE))
    return fees


def _position_impact(*, direction, est_cost, est_fees, overview, total_assets, ts_code) -> dict[str, Any]:
    impact: dict[str, Any] = {"before_weight": None, "after_weight": None, "cash_used": None}
    if overview is None or total_assets in (None, 0):
        return impact
    holding_mv = Decimal("0")
    for row in overview.get("positions") or []:
        if str(row.get("ts_code") or "").upper() == ts_code:
            holding_mv = _dec(row.get("market_value")) or Decimal("0")
            break
    impact["before_weight"] = _num(holding_mv / total_assets)
    if est_cost is None:
        return impact
    fees = est_fees or Decimal("0")
    if direction in ENTRY_DIRECTIONS:
        after_mv = holding_mv + est_cost
        impact["cash_used"] = _num(est_cost + fees)  # 现金占用(含费)
    elif direction in EXIT_DIRECTIONS:
        after_mv = holding_mv - est_cost
        impact["cash_used"] = _num(-(est_cost - fees))  # 卖出=现金回笼(负占用·扣费)
    else:
        return impact
    impact["after_weight"] = _num(after_mv / total_assets)
    return impact


def _risk_reward(*, direction, price, stop, target, qty) -> dict[str, Any]:
    out: dict[str, Any] = {"potential_gain": None, "potential_loss": None, "rr_ratio": None}
    if price is None or qty is None:
        return out
    if direction in ENTRY_DIRECTIONS:
        sign = Decimal("1")
    elif direction in EXIT_DIRECTIONS:
        sign = Decimal("-1")
    else:
        return out
    if target is not None:
        gain = (target - price) * qty * sign
        out["potential_gain"] = _num(gain)
    if stop is not None:
        loss = (price - stop) * qty * sign
        out["potential_loss"] = _num(loss)
    if out["potential_gain"] is not None and out["potential_loss"] not in (None, 0) and float(out["potential_loss"]) > 0:
        out["rr_ratio"] = round(float(out["potential_gain"]) / float(out["potential_loss"]), 4)
    return out


def _dec(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value))
    except Exception:  # noqa: BLE001
        return None


def _preferred_dec(primary: Any, fallback: Any) -> Decimal | None:
    """Use the explicit value whenever present, including a legitimate numeric zero."""
    if primary not in (None, ""):
        return _dec(primary)
    return _dec(fallback)


def _positive_or_none(value: Decimal | None) -> Decimal | None:
    """Keep only positive execution prices for preview calculations."""
    return value if value is not None and value > 0 else None


def _num(value: Any) -> float | None:
    if value is None:
        return None
    return float(value)
