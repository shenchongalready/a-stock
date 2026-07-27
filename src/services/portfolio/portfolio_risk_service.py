from __future__ import annotations

from datetime import date
from typing import Any

from src.config import decision_thresholds as thresholds
from src.services.factor.factor_service import compute_factor_snapshot
from src.services.factor.factor_snapshot_document_service import (
    enqueue_factor_snapshot_refresh,
    latest_factor_data_date,
    read_latest_factor_snapshot_documents,
)
from src.services.market.market_regime_service import compute_market_regime
from src.utils.coercion import parse_date as _parse_date
from src.utils.coercion import to_float as _to_float


FACTOR_KEYS = ("valuation", "quality", "growth", "leverage", "momentum", "liquidity", "event", "dividend_adjustment", "data_quality")


def analyze_portfolio_risk_exposure(
    portfolio_id: int | None = None,
    *,
    realtime: bool = True,
    overview: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if overview is None:
        raise ValueError("portfolio risk exposure requires account-scoped overview; legacy portfolio fallback is retired")
    total_value = float(overview.get("total_market_value") or 0)
    positions = list(overview.get("positions") or [])
    regime = compute_market_regime()

    factor_totals: dict[str, float] = {key: 0.0 for key in FACTOR_KEYS}
    factor_weights: dict[str, float] = {key: 0.0 for key in FACTOR_KEYS}
    factor_details: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    degrade_reasons: list[str] = []

    # PM-3b 子项2：因子层批读（9N→1)。批读所有持仓的因子 doc;缺/陈旧仓 fall-back 单股 live(persist=False)。
    pos_codes = [str(p.get("ts_code") or "") for p in positions if p.get("ts_code")]
    factor_docs = read_latest_factor_snapshot_documents(pos_codes)
    latest_data = latest_factor_data_date() if pos_codes else None
    used_as_of: list[date] = []
    fallback_count = 0
    failed_position_count = 0

    for pos in positions:
        weight = float(pos.get("weight") or 0)
        ts_code = str(pos.get("ts_code") or "")
        if not ts_code:
            continue
        entry = factor_docs.get(ts_code.upper())
        if entry is not None and entry.get("data_as_of") is not None and (latest_data is None or entry["data_as_of"] >= latest_data):
            snapshot = entry["document"]  # 新鲜 doc == live compute 输出（子项1 已证逐字等价）
            used_as_of.append(entry["data_as_of"])
        else:
            # 缺/陈旧仓 → fall-back 单股 live（完整 + 等价,persist=False 纯读)+ 异步刷
            try:
                snapshot = compute_factor_snapshot(ts_code, persist=False)
            except Exception:  # noqa: BLE001 - public evidence must not expose raw exception text
                failed_position_count += 1
                errors.append(
                    {
                        "ts_code": ts_code,
                        "error_code": "FACTOR_SNAPSHOT_UNAVAILABLE",
                        "error": "factor snapshot unavailable",
                    }
                )
                degrade_reasons.append(f"{ts_code}:factor_snapshot_unavailable")
                factor_details.append(_missing_factor_detail(pos, ts_code=ts_code, weight=weight))
                continue
            fallback_count += 1
            enqueue_factor_snapshot_refresh(ts_code, latest_data)
            fb_date = _parse_date(snapshot.get("factor_date"))
            if fb_date is not None:
                used_as_of.append(fb_date)
        scores = _scores_by_key(snapshot)
        for key, score in scores.items():
            if score is None:
                continue
            factor_totals[key] += weight * score
            factor_weights[key] += weight
        missing = list(((snapshot.get("summary") or {}).get("missing") or []))
        missing_actions = list(((snapshot.get("summary") or {}).get("missing_actions") or []))
        missing_diagnostics = dict(((snapshot.get("summary") or {}).get("missing_diagnostics") or {}))
        factor_details.append(
            {
                "ts_code": ts_code,
                "stock_name": pos.get("stock_name"),
                "industry": pos.get("industry"),
                "weight": weight,
                "market_value": pos.get("market_value"),
                "composite_score": snapshot.get("composite_score"),
                "composite_direction": snapshot.get("composite_direction"),
                "missing_factors": missing,
                "missing_actions": missing_actions,
                "missing_diagnostics": missing_diagnostics,
                "missing_reason": _missing_reason_text(missing_diagnostics, missing_actions),
                "scores": scores,
            }
        )

    factor_exposure = [
        {
            "factor": key,
            "label": _factor_label(key),
            "weighted_score": round(factor_totals[key] / factor_weights[key], 2) if factor_weights[key] else None,
            "coverage_weight": round(factor_weights[key], 4),
        }
        for key in FACTOR_KEYS
    ]
    style_exposure = _style_exposure(factor_exposure)
    concentration = {
        "top1_weight": overview.get("top1_weight") or 0,
        "top3_weight": overview.get("top3_weight") or 0,
        "hhi": overview.get("hhi") or 0,
    }
    has_positions = bool(factor_details)
    factor_budget = _factor_budget(factor_exposure, applicable=has_positions)
    stress_tests = _stress_tests(
        total_assets=float(overview.get("total_assets") or total_value or 0),
        total_market_value=total_value,
        industry_exposure=overview.get("industry_exposure") or [],
        factor_details=factor_details,
        regime=regime,
    )
    flags = _risk_flags(
        industry_exposure=overview.get("industry_exposure") or [],
        factor_exposure=factor_exposure,
        factor_details=factor_details,
        concentration=concentration,
        factor_budget=factor_budget,
        stress_tests=stress_tests,
    )
    explanations = _risk_explanations(
        industry_exposure=overview.get("industry_exposure") or [],
        factor_exposure=factor_exposure,
        style_exposure=style_exposure,
        factor_details=factor_details,
        concentration=concentration,
        regime=regime,
        factor_budget=factor_budget,
        stress_tests=stress_tests,
    )
    risk_level = _overall_risk_level(flags, explanations)
    # PM-3b 子项2 新鲜度（数据版本制,DE-FAB)：组合 data_as_of = 各仓因子 min as_of（最保守）。
    # fall-back 仓用最新数据 live 算 → 不拖 freshness;fallback_count 暴露物化覆盖（高=快照刷未跟上)。
    portfolio_as_of = min(used_as_of) if used_as_of else None
    if failed_position_count:
        portfolio_freshness = "degraded"
    elif not used_as_of:
        portfolio_freshness = "fresh"  # 空组合/无持仓:无因子数据可陈旧
    elif latest_data is None or portfolio_as_of >= latest_data:
        portfolio_freshness = "fresh"
    else:
        portfolio_freshness = "stale"
    confidence = _confidence(factor_details, factor_exposure)
    if failed_position_count and failed_position_count == len(factor_details):
        confidence = {
            **confidence,
            "score": 0.0,
            "level": "LOW",
            "position_weight_covered": 0.0,
        }
    return {
        "portfolio_id": portfolio_id,
        "account_id": overview.get("account_id"),
        "scope": overview.get("scope") or "legacy_portfolio",
        "realtime": realtime,
        "total_market_value": total_value,
        "current_cash": overview.get("current_cash") or 0.0,
        "total_assets": overview.get("total_assets") or total_value,
        "current_cash_ratio": overview.get("current_cash_ratio") or 0.0,
        "current_equity_ratio": overview.get("current_equity_ratio") or (1.0 if total_value else 0.0),
        "cash_flow_summary": overview.get("cash_flow_summary") or {},
        "asset_allocation": overview.get("asset_allocation") or {},
        "position_count": len(positions),
        "price_source": overview.get("price_source"),
        "quote_time": overview.get("quote_time"),
        "market_regime": regime,
        "industry_exposure": overview.get("industry_exposure") or [],
        "concentration": concentration,
        "factor_exposure": factor_exposure,
        "style_exposure": style_exposure,
        "factor_budget": factor_budget,
        "stress_tests": stress_tests,
        "risk_drivers": _risk_drivers(explanations, factor_budget, stress_tests),
        "position_factor_details": sorted(factor_details, key=lambda x: x.get("weight") or 0, reverse=True),
        "data_as_of": portfolio_as_of.isoformat() if portfolio_as_of else None,
        "latest_data_date": latest_data.isoformat() if latest_data else None,
        "freshness": portfolio_freshness,
        "degraded": bool(failed_position_count),
        "degrade_reasons": degrade_reasons,
        "factor_snapshot_fallback_count": fallback_count,
        "risk_flags": flags,
        "risk_level": risk_level,
        "risk_explanations": explanations,
        "confidence": confidence,
        "rule_limits": {
            "single_stock_warn": thresholds.RISK_SINGLE_STOCK_WARN_WEIGHT,
            "single_stock_high": thresholds.RISK_SINGLE_STOCK_HIGH_WEIGHT,
            "industry_warn": thresholds.RISK_INDUSTRY_WARN_WEIGHT,
            "industry_high": thresholds.RISK_INDUSTRY_HIGH_WEIGHT,
            "top3_warn": thresholds.RISK_TOP3_WARN_WEIGHT,
            "top3_high": thresholds.RISK_TOP3_HIGH_WEIGHT,
            "weak_factor_score": thresholds.RISK_WEAK_FACTOR_SCORE,
            "low_factor_coverage_weight": thresholds.RISK_LOW_FACTOR_COVERAGE_WEIGHT,
        },
        "errors": errors,
    }


def _missing_factor_detail(position: dict[str, Any], *, ts_code: str, weight: float) -> dict[str, Any]:
    diagnostics = {
        key: {
            "label": _factor_label(key),
            "reason": "factor snapshot unavailable",
        }
        for key in FACTOR_KEYS
    }
    return {
        "ts_code": ts_code,
        "stock_name": position.get("stock_name"),
        "industry": position.get("industry"),
        "weight": weight,
        "market_value": position.get("market_value"),
        "composite_score": None,
        "composite_direction": None,
        "missing_factors": list(FACTOR_KEYS),
        "missing_actions": [],
        "missing_diagnostics": diagnostics,
        "missing_reason": "factor snapshot unavailable",
        "scores": {key: None for key in FACTOR_KEYS},
    }


def _scores_by_key(snapshot: dict[str, Any]) -> dict[str, float | None]:
    out: dict[str, float | None] = {}
    for factor in snapshot.get("factors") or []:
        key = str(factor.get("key") or "")
        if key in FACTOR_KEYS:
            out[key] = _to_float(factor.get("score"))
    return out


def _style_exposure(factor_exposure: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_key = {row["factor"]: row.get("weighted_score") for row in factor_exposure}
    rows = [
        {"style": "价值", "score": by_key.get("valuation"), "description": "估值安全边际与分红/复权连续性"},
        {"style": "质量", "score": by_key.get("quality"), "description": "ROE、利润率、现金流与财务质量"},
        {"style": "成长", "score": by_key.get("growth"), "description": "收入与利润增长"},
        {"style": "动量", "score": by_key.get("momentum"), "description": "前复权价格趋势与回撤"},
        {"style": "事件", "score": by_key.get("event"), "description": "公告、热榜、资金流等事件验证闭环"},
    ]
    for row in rows:
        score = row.get("score")
        row["tilt"] = (
            "偏强"
            if isinstance(score, (int, float)) and score >= thresholds.RISK_STRONG_STYLE_SCORE
            else "偏弱"
            if isinstance(score, (int, float)) and score <= thresholds.RISK_WEAK_FACTOR_SCORE
            else "中性"
        )
    return rows


def _risk_flags(
    *,
    industry_exposure: list[dict[str, Any]],
    factor_exposure: list[dict[str, Any]],
    factor_details: list[dict[str, Any]],
    concentration: dict[str, Any],
    factor_budget: dict[str, Any],
    stress_tests: dict[str, Any],
) -> list[dict[str, Any]]:
    flags: list[dict[str, Any]] = []
    if (concentration.get("top1_weight") or 0) >= thresholds.RISK_CONCENTRATION_TOP1_FLAG_WEIGHT:
        flags.append({"level": "HIGH", "type": "concentration", "message": "单一持仓权重超过 25%，需要控制个股集中风险。"})
    if (concentration.get("top3_weight") or 0) >= thresholds.RISK_TOP3_HIGH_WEIGHT:
        flags.append({"level": "MEDIUM", "type": "concentration", "message": "前三大持仓权重较高，组合波动容易被少数股票主导。"})
    for row in industry_exposure:
        if str(row.get("industry") or "").upper() in {"UNKNOWN", "N/A", ""}:
            continue
        if (row.get("weight") or 0) >= thresholds.RISK_INDUSTRY_HIGH_WEIGHT:
            flags.append({"level": "HIGH", "type": "industry", "message": f"{row.get('industry')} 行业权重超过 35%。"})
    for row in factor_exposure:
        score = row.get("weighted_score")
        if score is not None and score <= thresholds.RISK_WEAK_FACTOR_SCORE:
            flags.append({"level": "MEDIUM", "type": "factor", "message": f"{row.get('label')}暴露偏弱，建议在报告中降低该因子置信度。"})
        if factor_details and (row.get("coverage_weight") or 0) < thresholds.RISK_LOW_FACTOR_COVERAGE_WEIGHT:
            flags.append({"level": "LOW", "type": "coverage", "message": f"{row.get('label')}覆盖不足，部分持仓缺少该因子数据。"})
    missing_names = [d.get("ts_code") for d in factor_details if d.get("missing_factors")]
    if missing_names:
        flags.append({"level": "LOW", "type": "data_quality", "message": f"{len(missing_names)} 只持仓仍有缺失因子：{', '.join(missing_names[:5])}"})
    if factor_budget.get("breach_count"):
        labels = "、".join(str(row.get("label")) for row in (factor_budget.get("breaches") or [])[:4])
        flags.append({"level": "MEDIUM", "type": "factor_budget", "message": f"因子预算触发超限：{labels}。"})
    worst = stress_tests.get("worst_case") or {}
    if abs(float(worst.get("loss_pct_of_assets") or 0)) >= thresholds.RISK_STRESS_HIGH_LOSS_PCT:
        flags.append({"level": "HIGH", "type": "stress_test", "message": f"压力测试最差情景损失约 {round(abs(float(worst.get('loss_pct_of_assets') or 0)) * 100, 1)}%。"})
    elif abs(float(worst.get("loss_pct_of_assets") or 0)) >= thresholds.RISK_STRESS_MEDIUM_LOSS_PCT:
        flags.append({"level": "MEDIUM", "type": "stress_test", "message": f"压力测试最差情景损失约 {round(abs(float(worst.get('loss_pct_of_assets') or 0)) * 100, 1)}%。"})
    return flags


def _risk_explanations(
    *,
    industry_exposure: list[dict[str, Any]],
    factor_exposure: list[dict[str, Any]],
    style_exposure: list[dict[str, Any]],
    factor_details: list[dict[str, Any]],
    concentration: dict[str, Any],
    regime: dict[str, Any],
    factor_budget: dict[str, Any],
    stress_tests: dict[str, Any],
) -> list[dict[str, Any]]:
    explanations: list[dict[str, Any]] = []
    known_industries = [
        row
        for row in industry_exposure
        if str(row.get("industry") or "").upper() not in {"UNKNOWN", "N/A", ""}
    ]
    unknown_industry_weight = sum(
        float(row.get("weight") or 0)
        for row in industry_exposure
        if str(row.get("industry") or "").upper() in {"UNKNOWN", "N/A", ""}
    )
    top_industries = [row for row in known_industries if (row.get("weight") or 0) >= thresholds.RISK_INDUSTRY_WARN_WEIGHT]
    explanations.append({
        "type": "industry_overload",
        "label": "行业过载",
        "level": "HIGH" if any((row.get("weight") or 0) >= thresholds.RISK_INDUSTRY_HIGH_WEIGHT for row in top_industries) else "MEDIUM" if top_industries else "LOW",
        "message": _industry_message(top_industries, unknown_weight=unknown_industry_weight),
        "evidence": {
            "known_overloads": top_industries[:5],
            "unknown_industry_weight": round(unknown_industry_weight, 4),
        },
    })

    weak_styles = [row for row in style_exposure if _to_float(row.get("score")) is not None and (_to_float(row.get("score")) or 0) <= thresholds.RISK_WEAK_FACTOR_SCORE]
    strong_styles = [row for row in style_exposure if _to_float(row.get("score")) is not None and (_to_float(row.get("score")) or 0) >= thresholds.RISK_STRONG_STYLE_SCORE]
    explanations.append({
        "type": "style_overload",
        "label": "风格过载",
        "level": "MEDIUM" if weak_styles else "LOW",
        "message": _style_message(weak_styles, strong_styles, regime),
        "evidence": {"weak": weak_styles, "strong": strong_styles, "regime": regime.get("market_phase")},
    })

    weak_factors = [row for row in factor_exposure if _to_float(row.get("weighted_score")) is not None and (_to_float(row.get("weighted_score")) or 0) <= thresholds.RISK_WEAK_FACTOR_SCORE]
    low_coverage = [row for row in factor_exposure if (row.get("coverage_weight") or 0) < thresholds.RISK_LOW_FACTOR_COVERAGE_WEIGHT]
    explanations.append({
        "type": "factor_overload",
        "label": "因子过载",
        "level": "HIGH" if factor_budget.get("breach_count", 0) >= 3 else "MEDIUM" if weak_factors or factor_budget.get("breach_count") else "LOW",
        "message": _factor_message(weak_factors, low_coverage, factor_budget),
        "evidence": {"weak_factors": weak_factors, "low_coverage": low_coverage, "factor_budget": factor_budget},
    })

    heavy_positions = [row for row in factor_details if (row.get("weight") or 0) >= thresholds.RISK_SINGLE_STOCK_WARN_WEIGHT]
    explanations.append({
        "type": "single_stock_overload",
        "label": "单票过载",
        "level": "HIGH" if (concentration.get("top1_weight") or 0) >= thresholds.RISK_SINGLE_STOCK_HIGH_WEIGHT else "MEDIUM" if heavy_positions else "LOW",
        "message": _single_stock_message(heavy_positions, concentration),
        "evidence": sorted(heavy_positions, key=lambda r: r.get("weight") or 0, reverse=True)[:8],
    })

    missing_positions = [row for row in factor_details if row.get("missing_factors")]
    missing_weight = sum(float(row.get("weight") or 0) for row in missing_positions)
    explanations.append({
        "type": "data_confidence",
        "label": "数据置信度",
        "level": "MEDIUM" if missing_weight >= thresholds.RISK_INDUSTRY_WARN_WEIGHT else "LOW" if missing_positions else "OK",
        "message": _data_confidence_message(missing_positions, missing_weight),
        "evidence": {
            "missing_position_count": len(missing_positions),
            "missing_weight": round(missing_weight, 4),
            "positions": missing_positions[:8],
        },
    })
    worst = stress_tests.get("worst_case") or {}
    worst_loss = abs(float(worst.get("loss_pct_of_assets") or 0))
    explanations.append({
        "type": "stress_test",
        "label": "压力测试",
        "level": "HIGH" if worst_loss >= thresholds.RISK_STRESS_HIGH_LOSS_PCT else "MEDIUM" if worst_loss >= thresholds.RISK_STRESS_MEDIUM_LOSS_PCT else "LOW",
        "message": _stress_message(stress_tests),
        "evidence": stress_tests,
    })
    return explanations


def _factor_budget(factor_exposure: list[dict[str, Any]], *, applicable: bool = True) -> dict[str, Any]:
    limits = thresholds.RISK_FACTOR_BUDGET_LIMITS
    rows: list[dict[str, Any]] = []
    for row in factor_exposure:
        key = str(row.get("factor") or "")
        limit = limits.get(key, {"min_score": 40, "min_coverage": thresholds.RISK_LOW_FACTOR_COVERAGE_WEIGHT, "label": row.get("label") or key})
        score = _to_float(row.get("weighted_score"))
        coverage = float(row.get("coverage_weight") or 0)
        score_gap = None if score is None else round(score - float(limit["min_score"]), 2)
        coverage_gap = round(coverage - float(limit["min_coverage"]), 4)
        status = "OK" if applicable else "NOT_APPLICABLE"
        reasons: list[str] = []
        if not applicable:
            reasons.append("组合无权益持仓")
        elif score is None:
            status = "WARN"
            reasons.append("缺少加权分数")
        elif score < float(limit["min_score"]):
            status = "BREACH"
            reasons.append(f"加权分 {round(score, 2)} 低于预算线 {limit['min_score']}")
        if applicable and coverage < float(limit["min_coverage"]):
            status = "BREACH" if status == "BREACH" else "WARN"
            reasons.append(f"覆盖权重 {round(coverage, 4)} 低于 {limit['min_coverage']}")
        rows.append({
            "factor": key,
            "label": limit["label"],
            "weighted_score": score,
            "coverage_weight": round(coverage, 4),
            "min_score": limit["min_score"],
            "min_coverage": limit["min_coverage"],
            "score_gap": score_gap,
            "coverage_gap": coverage_gap,
            "status": status,
            "reasons": reasons,
        })
    breaches = [row for row in rows if row["status"] == "BREACH"]
    warnings = [row for row in rows if row["status"] == "WARN"]
    return {
        "query_version": "factor_budget_v1",
        "limits": limits,
        "items": rows,
        "breaches": breaches,
        "warnings": warnings,
        "breach_count": len(breaches),
        "warning_count": len(warnings),
        "status": "BREACH" if breaches else "WARN" if warnings else "OK",
    }


def _stress_tests(
    *,
    total_assets: float,
    total_market_value: float,
    industry_exposure: list[dict[str, Any]],
    factor_details: list[dict[str, Any]],
    regime: dict[str, Any],
) -> dict[str, Any]:
    assets = total_assets if total_assets > 0 else total_market_value
    equity_ratio = (total_market_value / assets) if assets else 0.0
    top_position = max(factor_details, key=lambda row: float(row.get("market_value") or 0), default={})
    top_industry = max(industry_exposure, key=lambda row: float(row.get("market_value") or 0), default={})
    weak_factor_value = sum(
        float(row.get("market_value") or 0)
        for row in factor_details
        if (
            _to_float(row.get("composite_score")) is None
            or (_to_float(row.get("composite_score")) or 0) <= thresholds.POSITION_REDUCE_COMPOSITE_CUTOFF
            or row.get("missing_factors")
        )
    )
    weak_event_value = sum(
        float(row.get("market_value") or 0)
        for row in factor_details
        if (
            _to_float((row.get("scores") or {}).get("event")) is not None
            and (_to_float((row.get("scores") or {}).get("event")) or 0) <= thresholds.RISK_WEAK_FACTOR_SCORE
        )
    )
    phase = str(regime.get("market_phase") or "")
    market_shock = thresholds.RISK_MARKET_PULLBACK_SHOCK if phase in {"pullback", "risk_off", "weak"} else thresholds.RISK_MARKET_NORMAL_SHOCK
    scenarios = [
        _stress_row("market_systemic", "市场系统性下跌", total_market_value, market_shock, assets, f"按当前权益仓位 {round(equity_ratio * 100, 1)}% 估算"),
        _stress_row("top_position", "第一大持仓下跌", float(top_position.get("market_value") or 0), thresholds.RISK_TOP_POSITION_SHOCK, assets, str(top_position.get("ts_code") or "")),
        _stress_row("top_industry", "第一大行业回撤", float(top_industry.get("market_value") or 0), thresholds.RISK_TOP_INDUSTRY_SHOCK, assets, str(top_industry.get("industry") or "")),
        _stress_row("weak_factor_bucket", "弱因子/缺失因子持仓回撤", weak_factor_value, thresholds.RISK_WEAK_FACTOR_BUCKET_SHOCK, assets, "综合分低于 42 或存在缺失因子"),
        _stress_row("event_shock", "事件因子负面冲击", weak_event_value, thresholds.RISK_EVENT_SHOCK, assets, "事件因子偏弱持仓"),
    ]
    worst = min(scenarios, key=lambda row: float(row.get("loss_amount") or 0), default={})
    return {
        "query_version": "portfolio_stress_v1",
        "total_assets": round(assets, 2),
        "equity_ratio": round(equity_ratio, 4),
        "market_phase": phase,
        "scenarios": scenarios,
        "worst_case": worst,
    }


def _stress_row(key: str, label: str, exposed_value: float, shock: float, total_assets: float, note: str) -> dict[str, Any]:
    loss = float(exposed_value or 0) * float(shock)
    return {
        "scenario": key,
        "label": label,
        "exposed_value": round(float(exposed_value or 0), 2),
        "shock_pct": round(float(shock), 4),
        "loss_amount": round(loss, 2),
        "loss_pct_of_assets": round(loss / total_assets, 4) if total_assets else 0.0,
        "note": note,
    }


def _risk_drivers(
    explanations: list[dict[str, Any]],
    factor_budget: dict[str, Any],
    stress_tests: dict[str, Any],
) -> list[dict[str, Any]]:
    rows = [
        {
            "type": row.get("type"),
            "label": row.get("label"),
            "level": row.get("level"),
            "message": row.get("message"),
        }
        for row in explanations
        if str(row.get("level") or "").upper() in {"HIGH", "MEDIUM"}
    ]
    for row in (factor_budget.get("breaches") or [])[:3]:
        rows.append({"type": "factor_budget", "label": row.get("label"), "level": "MEDIUM", "message": "；".join(row.get("reasons") or [])})
    worst = stress_tests.get("worst_case") or {}
    if worst and abs(float(worst.get("loss_pct_of_assets") or 0)) > 0:
        rows.append({
            "type": "stress_test",
            "label": worst.get("label"),
            "level": "HIGH" if abs(float(worst.get("loss_pct_of_assets") or 0)) >= thresholds.RISK_STRESS_HIGH_LOSS_PCT else "MEDIUM",
            "message": f"最差压力损失 {round(abs(float(worst.get('loss_pct_of_assets') or 0)) * 100, 1)}%",
        })
    rank = {"HIGH": 0, "MEDIUM": 1, "LOW": 2, "OK": 3}
    return sorted(rows, key=lambda row: rank.get(str(row.get("level") or ""), 9))[:8]


def _industry_message(rows: list[dict[str, Any]], *, unknown_weight: float = 0.0) -> str:
    if not rows:
        if unknown_weight > 0:
            return f"尚有 {round(unknown_weight * 100, 1)}% 持仓缺少行业元数据，暂不据此判定行业过载。"
        return "行业分布未触发 25% 预警线。"
    top = rows[0]
    return f"{top.get('industry')} 权重 {round((top.get('weight') or 0) * 100, 1)}%，组合收益容易被单一行业 Beta 主导。"


def _style_message(weak: list[dict[str, Any]], strong: list[dict[str, Any]], regime: dict[str, Any]) -> str:
    phase = regime.get("market_phase") or regime.get("label") or "unknown"
    if weak:
        names = "、".join(str(row.get("style")) for row in weak[:3])
        return f"{names} 风格分数偏弱，当前市场状态 {phase} 下应降低相关结论权重。"
    if strong:
        names = "、".join(str(row.get("style")) for row in strong[:3])
        return f"{names} 风格相对占优，但仍需和市场状态 {phase} 一起判断。"
    return f"风格暴露整体中性，当前市场状态 {phase}。"


def _factor_message(weak: list[dict[str, Any]], low_coverage: list[dict[str, Any]], factor_budget: dict[str, Any] | None = None) -> str:
    parts: list[str] = []
    if weak:
        parts.append("弱因子：" + "、".join(str(row.get("label")) for row in weak[:4]))
    if low_coverage:
        parts.append("低覆盖：" + "、".join(str(row.get("label")) for row in low_coverage[:4]))
    breaches = (factor_budget or {}).get("breaches") or []
    if breaches:
        parts.append("预算超限：" + "、".join(str(row.get("label")) for row in breaches[:4]))
    return "；".join(parts) if parts else "组合因子暴露未触发明显弱项。"


def _stress_message(stress_tests: dict[str, Any]) -> str:
    worst = stress_tests.get("worst_case") or {}
    if not worst:
        return "压力测试暂无可用数据。"
    loss_pct = abs(float(worst.get("loss_pct_of_assets") or 0))
    return f"最差情景为{worst.get('label')}，估算损失约 {round(loss_pct * 100, 1)}% 总资产；{worst.get('note') or ''}"


def _single_stock_message(rows: list[dict[str, Any]], concentration: dict[str, Any]) -> str:
    top1 = float(concentration.get("top1_weight") or 0)
    top3 = float(concentration.get("top3_weight") or 0)
    if not rows:
        return f"单票权重未触发 15% 预警线，Top3 合计 {round(top3 * 100, 1)}%。"
    top = sorted(rows, key=lambda r: r.get("weight") or 0, reverse=True)[0]
    return f"{top.get('ts_code')} 单票权重 {round((top.get('weight') or 0) * 100, 1)}%，Top1={round(top1 * 100, 1)}%，Top3={round(top3 * 100, 1)}%。"


def _data_confidence_message(rows: list[dict[str, Any]], missing_weight: float) -> str:
    if not rows:
        return "持仓因子数据完整，组合解释置信度未因缺失数据下降。"
    examples = []
    for row in sorted(rows, key=lambda item: item.get("weight") or 0, reverse=True)[:3]:
        reason = str(row.get("missing_reason") or "")
        examples.append(f"{row.get('ts_code')}({reason[:32] or '缺少因子'})")
    suffix = "；" + "、".join(examples) if examples else ""
    return f"{len(rows)} 只持仓存在缺失因子，涉及权重约 {round(missing_weight * 100, 1)}%，组合解释置信度需要下调{suffix}。"


def _missing_reason_text(diagnostics: dict[str, Any], actions: list[dict[str, Any]]) -> str | None:
    parts: list[str] = []
    for key, item in diagnostics.items():
        label = item.get("label") or key
        reason = item.get("reason") or ""
        parts.append(f"{label}: {reason}")
    if parts:
        return "；".join(parts)
    if actions:
        labels = [str(item.get("label") or item.get("key")) for item in actions[:4]]
        return "建议补充：" + "、".join(labels)
    return None


def _overall_risk_level(flags: list[dict[str, Any]], explanations: list[dict[str, Any]]) -> str:
    levels = [str(item.get("level") or "") for item in [*flags, *explanations]]
    if "HIGH" in levels:
        return "HIGH"
    if "MEDIUM" in levels:
        return "MEDIUM"
    return "LOW"


def _confidence(details: list[dict[str, Any]], factor_exposure: list[dict[str, Any]]) -> dict[str, Any]:
    if not details:
        return {
            "score": 100.0,
            "level": "HIGH",
            "missing_weight": 0.0,
            "factor_coverage_avg": 1.0,
            "position_weight_covered": 0.0,
        }
    total_weight = sum(float(row.get("weight") or 0) for row in details)
    missing_weight = sum(float(row.get("weight") or 0) for row in details if row.get("missing_factors"))
    coverage_values = [float(row.get("coverage_weight") or 0) for row in factor_exposure]
    avg_coverage = sum(coverage_values) / len(coverage_values) if coverage_values else 0.0
    score = max(
        0.0,
        min(
            100.0,
            100.0
            - missing_weight * thresholds.RISK_CONFIDENCE_MISSING_WEIGHT_PENALTY
            - max(0.0, thresholds.RISK_CONFIDENCE_COVERAGE_FLOOR - avg_coverage) * thresholds.RISK_CONFIDENCE_COVERAGE_PENALTY,
        ),
    )
    return {
        "score": round(score, 1),
        "level": "HIGH" if score >= thresholds.RISK_CONFIDENCE_HIGH_CUTOFF else "MEDIUM" if score >= thresholds.RISK_CONFIDENCE_MEDIUM_CUTOFF else "LOW",
        "missing_weight": round(missing_weight, 4),
        "factor_coverage_avg": round(avg_coverage, 4),
        "position_weight_covered": round(total_weight - missing_weight, 4),
    }


def _factor_label(key: str) -> str:
    return {
        "valuation": "估值",
        "quality": "质量",
        "growth": "成长",
        "leverage": "杠杆",
        "momentum": "动量",
        "liquidity": "流动性",
        "event": "事件",
        "dividend_adjustment": "分红除权",
        "data_quality": "数据质量",
    }.get(key, key)
