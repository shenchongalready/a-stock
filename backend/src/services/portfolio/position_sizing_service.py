from __future__ import annotations

from typing import Any

from src.config import decision_thresholds as thresholds
from src.services.market.tradable_universe_service import tradable_snapshot
from src.utils.coercion import to_float as _to_float


def generate_position_suggestions(
    portfolio_id: int | None = None,
    *,
    realtime: bool = True,
    exposure: dict[str, Any] | None = None,
    max_single_weight: float = 0.20,
    max_industry_weight: float = 0.35,
    max_drawdown_budget: float = 0.12,
) -> dict[str, Any]:
    if exposure is None:
        raise ValueError("position suggestions require account-scoped exposure; legacy portfolio fallback is retired")
    regime = exposure.get("market_regime") or {}
    phase = str(regime.get("market_phase") or "")
    risk_off = phase in {"pullback", "risk_off", "weak"}
    policy = _portfolio_policy(
        phase=phase,
        risk_level=str(exposure.get("risk_level") or "LOW"),
        confidence=exposure.get("confidence") or {},
        factor_budget=exposure.get("factor_budget") or {},
        stress_tests=exposure.get("stress_tests") or {},
        max_single_weight=max_single_weight,
        max_industry_weight=max_industry_weight,
        max_drawdown_budget=max_drawdown_budget,
    )
    # RS-5(公式科学性维修复车G·2026-07-11):统一资产轴——原 suggestions 权重在股票市值空间
    # (Σ≡1),而 target_equity_exposure 是总资产口径,_scale_targets_to_policy 跨轴压缩(高现金
    # 账户被过度压缩、无法表达「加仓至 85% 资产」)。恒等换算 asset_weight = stock_weight ×
    # current_equity_ratio(exposure 自带),current_weight/target_*/上限比较/gross 全走资产轴。
    equity_ratio = float(exposure.get("current_equity_ratio") or 0) or 1.0
    industry_weights = {
        row.get("industry"): float(row.get("weight") or 0) * equity_ratio
        for row in exposure.get("industry_exposure") or []
    }

    suggestions: list[dict[str, Any]] = []
    for detail in exposure.get("position_factor_details") or []:
        weight = float(detail.get("weight") or 0) * equity_ratio
        score = _to_float(detail.get("composite_score"))
        scores = detail.get("scores") or {}
        industry = detail.get("industry")
        ts_code = str(detail.get("ts_code") or "")
        tradable = _tradable_for_suggestion(ts_code)
        industry_weight = industry_weights.get(industry, 0.0)
        action, target_low, target_high, reasons = _suggest_one(
            weight=weight,
            score=score,
            scores=scores,
            risk_off=risk_off,
            industry_weight=industry_weight,
            max_single_weight=policy["max_single_weight"],
            max_industry_weight=policy["max_industry_weight"],
            missing_factors=detail.get("missing_factors") or [],
            confidence_score=policy["confidence_score"],
            factor_budget=policy.get("factor_budget") or {},
        )
        if tradable.get("can_enter") is False and action == "ADD":
            action = "WATCH"
            target_low = min(weight, target_low)
            target_high = min(weight, target_high)
            reasons.append(f"可交易域过滤: {', '.join(tradable.get('reasons') or ['cannot_enter'])}，不产生新增买入建议。")
        target_low, target_high = _normalize_target_range(target_low, target_high, max_single_weight=policy["max_single_weight"])
        suggestions.append(
            {
                "ts_code": detail.get("ts_code"),
                "stock_name": detail.get("stock_name"),
                "industry": industry,
                "current_weight": round(weight, 4),
                "target_weight_low": round(max(0.0, target_low), 4),
                "target_weight_high": round(max(0.0, target_high), 4),
                "action": action,
                "action_label": _action_label(action),
                "composite_score": score,
                "key_reasons": reasons,
                "risk_notes": _risk_notes(
                    weight=weight,
                    industry_weight=industry_weight,
                    max_single_weight=policy["max_single_weight"],
                    max_industry_weight=policy["max_industry_weight"],
                ),
                "risk_budget": _position_risk_budget(
                    weight=weight,
                    target_high=target_high,
                    score=score,
                    missing_factors=detail.get("missing_factors") or [],
                    policy=policy,
                ),
                "tradable_universe": tradable,
            }
        )

    suggestions.sort(key=lambda row: (_action_rank(row["action"]), -(row.get("current_weight") or 0)))
    suggestions = _scale_targets_to_policy(suggestions, policy["target_equity_exposure"])
    gross_target = sum(float(row.get("target_weight_high") or 0) for row in suggestions)
    cash_plan = _cash_plan(exposure, policy)
    return {
        "portfolio_id": portfolio_id,
        "account_id": exposure.get("account_id"),
        "scope": exposure.get("scope") or "legacy_portfolio",
        "realtime": realtime,
        "max_single_weight": policy["max_single_weight"],
        "max_industry_weight": policy["max_industry_weight"],
        "max_drawdown_budget": max_drawdown_budget,
        "market_phase": phase,
        "market_regime_label": regime.get("label") or regime.get("market_label"),
        "risk_off": risk_off,
        "gross_target_upper": round(gross_target, 4),
        "target_equity_exposure": policy["target_equity_exposure"],
        "suggested_cash_ratio": policy["suggested_cash_ratio"],
        "cash": cash_plan,
        "asset_allocation": exposure.get("asset_allocation") or {},
        "policy": policy,
        "stress_tests": exposure.get("stress_tests") or {},
        "factor_budget": exposure.get("factor_budget") or {},
        "summary": _summary(suggestions, risk_off=risk_off, policy=policy, cash_plan=cash_plan),
        "suggestions": suggestions,
        "source_exposure": {
            "total_market_value": exposure.get("total_market_value"),
            "current_cash": exposure.get("current_cash"),
            "total_assets": exposure.get("total_assets"),
            "current_cash_ratio": exposure.get("current_cash_ratio"),
            "current_equity_ratio": exposure.get("current_equity_ratio"),
            "cash_flow_summary": exposure.get("cash_flow_summary") or {},
            "asset_allocation": exposure.get("asset_allocation") or {},
            "quote_time": exposure.get("quote_time"),
            "risk_flags": exposure.get("risk_flags") or [],
            "risk_level": exposure.get("risk_level"),
            "risk_explanations": exposure.get("risk_explanations") or [],
            "confidence": exposure.get("confidence") or {},
        },
    }


def _tradable_for_suggestion(ts_code: str) -> dict[str, Any]:
    if not ts_code:
        return {"is_tradable": None, "can_enter": None, "can_exit": None, "reasons": ["missing_ts_code"]}
    try:
        return tradable_snapshot(ts_code)
    except Exception:  # noqa: BLE001
        return {"ts_code": ts_code, "is_tradable": None, "can_enter": None, "can_exit": None, "reasons": ["tradable_check_unavailable"]}


def _cash_plan(exposure: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any]:
    total_assets = _to_float(exposure.get("total_assets")) or 0.0
    market_value = _to_float(exposure.get("total_market_value")) or 0.0
    current_cash = _to_float(exposure.get("current_cash")) or 0.0
    suggested_cash_ratio = _to_float(policy.get("suggested_cash_ratio")) or 0.0
    target_equity_ratio = _to_float(policy.get("target_equity_exposure")) or 0.0
    target_cash_value = total_assets * suggested_cash_ratio if total_assets else 0.0
    target_equity_value = total_assets * target_equity_ratio if total_assets else 0.0
    cash_adjustment = target_cash_value - current_cash
    equity_adjustment = target_equity_value - market_value
    return {
        "current_cash": round(current_cash, 2),
        "stock_market_value": round(market_value, 2),
        "total_assets": round(total_assets, 2),
        "current_cash_ratio": round(float(exposure.get("current_cash_ratio") or 0.0), 4),
        "current_equity_ratio": round(float(exposure.get("current_equity_ratio") or 0.0), 4),
        "suggested_cash_ratio": round(suggested_cash_ratio, 4),
        "target_equity_exposure": round(target_equity_ratio, 4),
        "suggested_cash_amount": round(target_cash_value, 2),
        "target_equity_value": round(target_equity_value, 2),
        "cash_adjustment_amount": round(cash_adjustment, 2),
        "equity_adjustment_amount": round(equity_adjustment, 2),
        "needs_cash_increase": cash_adjustment > 0,
        "cash_flow_summary": exposure.get("cash_flow_summary") or {},
    }


def _portfolio_policy(
    *,
    phase: str,
    risk_level: str,
    confidence: dict[str, Any],
    factor_budget: dict[str, Any],
    stress_tests: dict[str, Any],
    max_single_weight: float,
    max_industry_weight: float,
    max_drawdown_budget: float,
) -> dict[str, Any]:
    target = thresholds.POSITION_BASE_TARGET_EQUITY
    rules: list[str] = ["基础目标权益仓位 85%。"]
    if phase in {"pullback", "risk_off", "weak"}:
        target -= thresholds.POSITION_PULLBACK_TARGET_PENALTY
        rules.append("市场弱势或回撤期，目标权益仓位下调 25%。")
    # RS-4(公式科学性维修复车G·2026-07-11):regime producer 实产枚举 {risk_on,risk_off,rebound,
    # pullback,neutral}(market_regime_service),neutral=「震荡均衡」;原集合只查 volatile/sideways
    # (producer 永不产)= 震荡罚减死分支。补 neutral 使罚减真生效;旧词保留防枚举扩展。
    elif phase in {"neutral", "volatile", "sideways"}:
        target -= thresholds.POSITION_SIDEWAYS_TARGET_PENALTY
        rules.append("市场震荡，目标权益仓位下调 10%。")

    if risk_level == "HIGH":
        target -= thresholds.POSITION_RISK_HIGH_TARGET_PENALTY
        rules.append("组合风险等级 HIGH，额外下调 15%。")
    elif risk_level == "MEDIUM":
        target -= thresholds.POSITION_RISK_MEDIUM_TARGET_PENALTY
        rules.append("组合风险等级 MEDIUM，额外下调 8%。")

    # 修复车 DF-1:缺失置信度按低置信处理(保守向)——旧版 or 100.0 造满分,越缺数据越敢加仓
    confidence_score = _to_float(confidence.get("score"))
    if confidence_score is None:
        target -= thresholds.POSITION_LOW_CONFIDENCE_TARGET_PENALTY
        rules.append("数据置信度缺失，按低置信处理：降低总仓位并避免主动加仓。")
    elif confidence_score < thresholds.POSITION_CONFIDENCE_MIN_SCORE:
        target -= thresholds.POSITION_LOW_CONFIDENCE_TARGET_PENALTY
        rules.append("数据置信度低于 60，降低总仓位并避免主动加仓。")

    breach_count = int(factor_budget.get("breach_count") or 0)
    if breach_count >= thresholds.POSITION_FACTOR_BREACH_HIGH_COUNT:
        target -= thresholds.POSITION_FACTOR_BREACH_HIGH_PENALTY
        rules.append(f"因子预算 {breach_count} 项超限，目标权益仓位下调 12%。")
    elif breach_count > 0:
        target -= thresholds.POSITION_FACTOR_BREACH_LOW_PENALTY
        rules.append(f"因子预算 {breach_count} 项超限，目标权益仓位下调 6%。")

    worst = (stress_tests.get("worst_case") or {}) if isinstance(stress_tests, dict) else {}
    worst_loss = abs(float(worst.get("loss_pct_of_assets") or 0))
    if worst_loss > float(max_drawdown_budget):
        target -= thresholds.POSITION_STRESS_OVER_BUDGET_PENALTY
        rules.append(
            f"压力测试最差损失 {round(worst_loss * 100, 1)}% 超过回撤预算 {round(float(max_drawdown_budget) * 100, 1)}%，目标权益仓位下调 12%。"
        )
    elif worst_loss > float(max_drawdown_budget) * thresholds.POSITION_STRESS_NEAR_BUDGET_RATIO:
        target -= thresholds.POSITION_STRESS_NEAR_BUDGET_PENALTY
        rules.append("压力测试接近回撤预算，目标权益仓位下调 6%。")

    target = round(max(thresholds.POSITION_TARGET_EQUITY_MIN, min(thresholds.POSITION_TARGET_EQUITY_MAX, target)), 4)
    single_cap = float(max_single_weight)
    industry_cap = float(max_industry_weight)
    if target <= thresholds.POSITION_DEFENSIVE_TARGET_CUTOFF:
        single_cap = min(single_cap, thresholds.POSITION_DEFENSIVE_SINGLE_CAP)
        industry_cap = min(industry_cap, thresholds.POSITION_DEFENSIVE_INDUSTRY_CAP)
        rules.append("防守仓位下单票上限压到 15%、行业上限压到 28%。")

    return {
        "target_equity_exposure": target,
        "suggested_cash_ratio": round(max(0.0, 1.0 - target), 4),
        "max_single_weight": round(single_cap, 4),
        "max_industry_weight": round(industry_cap, 4),
        "max_drawdown_budget": round(float(max_drawdown_budget), 4),
        "risk_level": risk_level,
        "confidence_score": round(confidence_score, 1) if confidence_score is not None else None,
        "factor_budget_status": factor_budget.get("status"),
        "factor_budget_breach_count": breach_count,
        "worst_stress_loss_pct": round(worst_loss, 4),
        "factor_budget": factor_budget,
        "stress_worst_case": worst,
        "rules": rules,
    }


def _suggest_one(
    *,
    weight: float,
    score: float | None,
    scores: dict[str, Any],
    risk_off: bool,
    industry_weight: float,
    max_single_weight: float,
    max_industry_weight: float,
    missing_factors: list[str],
    confidence_score: float | None,
    factor_budget: dict[str, Any],
) -> tuple[str, float, float, list[str]]:
    reasons: list[str] = []
    quality = _to_float(scores.get("quality"))
    momentum = _to_float(scores.get("momentum"))
    valuation = _to_float(scores.get("valuation"))
    event = _to_float(scores.get("event"))

    if score is None:
        reasons.append("综合因子缺失，暂不主动加仓。")
        return "WATCH", max(0.0, weight * thresholds.POSITION_MISSING_SCORE_LOW_MULTIPLIER), min(weight, max_single_weight), reasons
    if missing_factors:
        reasons.append(f"仍有缺失因子：{', '.join(missing_factors[:3])}。")
    if confidence_score is None or confidence_score < thresholds.POSITION_CONFIDENCE_MIN_SCORE:
        # DF-1:缺失与偏低同收紧(保守向)
        reasons.append("组合数据置信度缺失或偏低，主动加仓条件收紧。")
    weak_budget_factors = _weak_budget_factors(scores, factor_budget)
    if weak_budget_factors:
        reasons.append(f"相关因子预算偏弱：{', '.join(weak_budget_factors[:3])}。")
    if risk_off:
        reasons.append("市场状态偏弱，仓位建议整体防守。")
    if industry_weight >= max_industry_weight:
        reasons.append("所在行业权重接近或超过上限。")
    if weight >= max_single_weight:
        reasons.append("当前个股权重超过单票上限。")

    if weight >= max_single_weight * thresholds.POSITION_OVER_CAP_BUFFER or (risk_off and industry_weight >= max_industry_weight):
        reasons.append("集中度约束优先，先把权重压回风险上限附近。")
        return (
            "REDUCE",
            min(weight * thresholds.POSITION_OVER_CAP_REDUCE_LOW_MULTIPLIER, max_single_weight * thresholds.POSITION_OVER_CAP_TARGET_CAP_MULTIPLIER),
            min(weight * thresholds.POSITION_OVER_CAP_REDUCE_HIGH_MULTIPLIER, max_single_weight),
            reasons,
        )

    can_add = (
        not risk_off
        and confidence_score is not None  # DF-1:缺置信度禁加仓
        and confidence_score >= thresholds.POSITION_CONFIDENCE_MIN_SCORE
        and not weak_budget_factors
        and industry_weight < max_industry_weight
        and weight < max_single_weight
    )
    if score >= thresholds.POSITION_ADD_COMPOSITE_CUTOFF and can_add:
        reasons.append("综合因子较强，且集中度约束允许。")
        return "ADD", weight, min(max_single_weight, weight + thresholds.POSITION_ADD_TARGET_STEP), reasons
    # 修复车 DF-3:与 :306 REDUCE 分支同 is-not-None 口径——不再虚造 50 中性分;
    # 两门槛(53.8/65.7)均 >50,缺失原本就过不了门 → 此改零行为变化、只除虚造
    if (
        score >= thresholds.POSITION_HOLD_COMPOSITE_CUTOFF
        and momentum is not None
        and momentum >= thresholds.POSITION_HOLD_MOMENTUM_CUTOFF
        and quality is not None
        and quality >= thresholds.POSITION_HOLD_QUALITY_CUTOFF
    ):
        reasons.append("综合因子处于可持有区间。")
        return "HOLD", max(0.0, weight * thresholds.POSITION_HOLD_LOW_MULTIPLIER), min(max_single_weight, weight * thresholds.POSITION_HOLD_HIGH_MULTIPLIER), reasons
    if (
        score <= thresholds.POSITION_REDUCE_COMPOSITE_CUTOFF
        or (quality is not None and quality <= thresholds.POSITION_REDUCE_QUALITY_CUTOFF)
        or (momentum is not None and momentum <= thresholds.POSITION_REDUCE_MOMENTUM_CUTOFF)
    ):
        reasons.append("综合/质量/动量存在明显弱项。")
        return "REDUCE", max(0.0, weight * thresholds.POSITION_REDUCE_LOW_MULTIPLIER), max(0.0, weight * thresholds.POSITION_REDUCE_HIGH_MULTIPLIER), reasons
    if event is not None and event >= thresholds.POSITION_WATCH_EVENT_CUTOFF and valuation is not None and valuation >= thresholds.POSITION_WATCH_VALUATION_CUTOFF:
        reasons.append("事件与估值支持观察，等待趋势确认。")
        return "WATCH", max(0.0, weight * thresholds.POSITION_WATCH_LOW_MULTIPLIER), min(max_single_weight, weight * thresholds.POSITION_WATCH_HIGH_MULTIPLIER), reasons
    reasons.append("信号混合，维持观察。")
    return "WATCH", max(0.0, weight * thresholds.POSITION_DEFAULT_WATCH_MULTIPLIER), min(max_single_weight, weight), reasons


def _normalize_target_range(low: float, high: float, *, max_single_weight: float) -> tuple[float, float]:
    low = max(0.0, min(low, max_single_weight))
    high = max(0.0, min(high, max_single_weight))
    if low > high:
        low, high = high, low
    return low, high


def _scale_targets_to_policy(rows: list[dict[str, Any]], target_equity: float) -> list[dict[str, Any]]:
    gross_high = sum(float(row.get("target_weight_high") or 0) for row in rows)
    if gross_high <= target_equity or gross_high <= 0:
        return rows
    ratio = target_equity / gross_high
    out: list[dict[str, Any]] = []
    for row in rows:
        new_row = dict(row)
        new_row["target_weight_low"] = round(float(row.get("target_weight_low") or 0) * ratio, 4)
        new_row["target_weight_high"] = round(float(row.get("target_weight_high") or 0) * ratio, 4)
        new_row["key_reasons"] = [
            *(row.get("key_reasons") or []),
            f"目标仓位合计超过总风险预算，按 {round(ratio * 100, 1)}% 比例压缩。",
        ]
        out.append(new_row)
    return out


def _position_risk_budget(
    *,
    weight: float,
    target_high: float,
    score: float | None,
    missing_factors: list[str],
    policy: dict[str, Any],
) -> dict[str, Any]:
    score_adj = (
        thresholds.POSITION_MISSING_FACTOR_BUDGET_MULTIPLIER
        if score is None
        else max(
            thresholds.POSITION_SCORE_BUDGET_MIN_MULTIPLIER,
            min(thresholds.POSITION_SCORE_BUDGET_MAX_MULTIPLIER, float(score) / thresholds.POSITION_SCORE_BUDGET_DENOMINATOR),
        )
    )
    if missing_factors:
        score_adj *= thresholds.POSITION_MISSING_FACTOR_BUDGET_MULTIPLIER
    budget = min(float(policy["max_drawdown_budget"]) * score_adj, float(policy["max_drawdown_budget"]))
    return {
        "current_weight": round(weight, 4),
        "target_weight_high": round(target_high, 4),
        "max_loss_budget_pct": round(budget, 4),
        "confidence_penalty": bool(missing_factors),
    }


def _risk_notes(*, weight: float, industry_weight: float, max_single_weight: float, max_industry_weight: float) -> list[str]:
    notes: list[str] = []
    if weight >= max_single_weight:
        notes.append("个股超上限")
    if industry_weight >= max_industry_weight:
        notes.append("行业超上限")
    return notes


def _summary(rows: list[dict[str, Any]], *, risk_off: bool, policy: dict[str, Any], cash_plan: dict[str, Any]) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["action"]] = counts.get(row["action"], 0) + 1
    return {
        "counts": counts,
        "stance": "防守优先，减少追高和扩张仓位" if risk_off else "因子强者可小幅倾斜，但仍受集中度和风险预算约束",
        "reduce_count": counts.get("REDUCE", 0),
        "add_count": counts.get("ADD", 0),
        "target_equity_exposure": policy["target_equity_exposure"],
        "suggested_cash_ratio": policy["suggested_cash_ratio"],
        "current_cash_ratio": cash_plan.get("current_cash_ratio"),
        "cash_adjustment_amount": cash_plan.get("cash_adjustment_amount"),
        "factor_budget_status": policy.get("factor_budget_status"),
        "factor_budget_breach_count": policy.get("factor_budget_breach_count"),
        "worst_stress_loss_pct": policy.get("worst_stress_loss_pct"),
        "policy_rules": policy["rules"],
    }


def _weak_budget_factors(scores: dict[str, Any], factor_budget: dict[str, Any]) -> list[str]:
    weak: list[str] = []
    for item in factor_budget.get("breaches") or []:
        key = str(item.get("factor") or "")
        score = _to_float(scores.get(key))
        min_score = _to_float(item.get("min_score"))
        if score is not None and min_score is not None and score < min_score:
            weak.append(str(item.get("label") or key))
    return weak


def _action_label(action: str) -> str:
    return {
        "ADD": "可小幅加仓",
        "HOLD": "持有",
        "WATCH": "观察",
        "REDUCE": "减仓",
        "EXIT": "退出",
    }.get(action, action)


def _action_rank(action: str) -> int:
    return {"REDUCE": 0, "WATCH": 1, "HOLD": 2, "ADD": 3, "EXIT": 4}.get(action, 9)
