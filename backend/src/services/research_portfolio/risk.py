from __future__ import annotations

from src.services.research_portfolio.common import *  # noqa: F403
from src.services.research_portfolio.backtest import backtest_research_portfolio
from src.services.research_portfolio.comparison import _portfolio_constraints, _stock_metadata_by_code

def assess_risk_budget(
    user_id: int,
    portfolio_id: int,
    *,
    days: int = 250,
) -> dict[str, Any]:
    backtest = backtest_research_portfolio(user_id, portfolio_id, days=days)
    portfolio = backtest["portfolio"]
    constraints = _portfolio_constraints(portfolio)
    positions = [
        {
            "ts_code": row["ts_code"],
            "stock_name": row.get("stock_name"),
            "target_weight": _decimal(row.get("target_weight")),
        }
        for row in backtest.get("positions") or []
    ]
    metadata_by_code = _stock_metadata_by_code([str(row["ts_code"]) for row in positions])
    stock_weight = sum((_decimal(row["target_weight"]) for row in positions), ZERO)
    cash_weight = max(ZERO, Decimal("1") - stock_weight)
    top_position = max(positions, key=lambda row: _decimal(row["target_weight"]), default=None)
    industry_weights: dict[str, Decimal] = {}
    for row in positions:
        metadata = metadata_by_code.get(str(row["ts_code"]), {})
        industry = str(metadata.get("industry") or metadata.get("sw_industry_l1") or "UNKNOWN")
        if industry == "UNKNOWN":
            continue
        industry_weights[industry] = industry_weights.get(industry, ZERO) + _decimal(row["target_weight"])
    top_industry = max(industry_weights.items(), key=lambda item: item[1], default=(None, ZERO))
    concentration_hhi = sum((_decimal(row["target_weight"]) ** 2 for row in positions), ZERO)
    metrics = {
        "stock_weight": stock_weight,
        "cash_weight": cash_weight,
        "position_count": len(positions),
        "top_position_weight": _decimal(top_position["target_weight"]) if top_position else ZERO,
        "top_position": top_position,
        "top_industry": top_industry[0],
        "top_industry_weight": top_industry[1],
        "concentration_hhi": concentration_hhi,
        "max_drawdown": backtest["summary"].get("max_drawdown") or 0,
        "volatility": backtest["summary"].get("volatility") or 0,
        "sharpe": backtest["summary"].get("sharpe") or 0,
        "coverage_status": backtest["summary"]["coverage"].get("status"),
        "coverage_missing_count": backtest["summary"]["coverage"].get("missing_count") or 0,
    }
    stress_tests = _research_portfolio_stress_tests(
        positions=positions,
        industry_weights=industry_weights,
        stock_weight=stock_weight,
    )
    violations: list[dict[str, Any]] = []
    _append_limit_violation(
        violations,
        type_="single_weight",
        message="单票目标权重超过预算",
        actual=_decimal(metrics["top_position_weight"]),
        limit=constraints["max_single_weight"],
        severity="high",
        subject=(top_position or {}).get("ts_code"),
    )
    _append_limit_violation(
        violations,
        type_="industry_weight",
        message="行业目标权重超过预算",
        actual=_decimal(metrics["top_industry_weight"]),
        limit=constraints["max_industry_weight"],
        severity="high",
        subject=metrics["top_industry"],
    )
    _append_limit_violation(
        violations,
        type_="drawdown_budget",
        message="回测最大回撤超过预算",
        actual=abs(_decimal(metrics["max_drawdown"])),
        limit=constraints["max_drawdown_budget"],
        severity="high",
    )
    _append_limit_violation(
        violations,
        type_="volatility_budget",
        message="年化波动率超过预算",
        actual=_decimal(metrics["volatility"]),
        limit=constraints["max_volatility"],
        severity="medium",
    )
    if int(metrics["coverage_missing_count"]) > 0:
        violations.append(
            {
                "type": "data_coverage",
                "severity": "medium",
                "message": "部分目标持仓缺少回测行情，风险评估置信度下降",
                "actual": metrics["coverage_missing_count"],
                "limit": 0,
            }
        )
    hhi_limit = _config_decimal(scoring.RESEARCH_PORTFOLIO_CONCENTRATION_HHI_WARN)
    if concentration_hhi > hhi_limit:
        violations.append(
            {
                "type": "concentration_hhi",
                "severity": "medium",
                "message": "目标权重集中度偏高",
                "actual": concentration_hhi,
                "limit": hhi_limit,
            }
        )
    worst_stress = stress_tests.get("worst_case") or {}
    if abs(_decimal(worst_stress.get("loss_pct_of_assets"))) > constraints["max_drawdown_budget"]:
        violations.append(
            {
                "type": "stress_budget",
                "severity": "high",
                "message": "压力测试最差情景超过回撤预算",
                "actual": abs(_decimal(worst_stress.get("loss_pct_of_assets"))),
                "limit": constraints["max_drawdown_budget"],
                "subject": worst_stress.get("label"),
            }
        )
    risk_score = _research_portfolio_risk_score(violations)
    risk_level = _research_portfolio_risk_level(risk_score)
    missing = int(metrics["coverage_missing_count"])
    confidence = max(
        scoring.RESEARCH_PORTFOLIO_CONFIDENCE_MIN,
        min(scoring.RESEARCH_PORTFOLIO_CONFIDENCE_MAX, 1.0 - missing / max(len(positions), 1)),
    )
    return {
        "portfolio": portfolio,
        "params": {"days": days},
        "budget": {
            "cash_ratio_target": constraints["cash_ratio_target"],
            "max_single_weight": constraints["max_single_weight"],
            "max_industry_weight": constraints["max_industry_weight"],
            "max_drawdown_budget": constraints["max_drawdown_budget"],
            "max_volatility": constraints["max_volatility"],
        },
        "metrics": metrics,
        "stress_tests": stress_tests,
        "violations": violations,
        "summary": {
            "risk_score": risk_score,
            "risk_level": risk_level,
            "confidence": confidence,
            "violation_count": len(violations),
            "high_count": sum(1 for row in violations if row["severity"] == "high"),
            "medium_count": sum(1 for row in violations if row["severity"] == "medium"),
        },
        "backtest_summary": backtest["summary"],
    }

def _research_portfolio_stress_tests(
    *,
    positions: list[dict[str, Any]],
    industry_weights: dict[str, Decimal],
    stock_weight: Decimal,
) -> dict[str, Any]:
    top_position = max(positions, key=lambda row: _decimal(row.get("target_weight")), default=None)
    top_industry = max(industry_weights.items(), key=lambda item: item[1], default=(None, ZERO))
    scenarios = [
        _research_stress_row(
            "market_systemic",
            "目标组合权益仓位系统性下跌",
            stock_weight,
            _config_decimal(scoring.RESEARCH_PORTFOLIO_STRESS_MARKET_SYSTEMIC),
            "按目标股票仓位估算",
        ),
        _research_stress_row(
            "top_position",
            "第一大目标持仓下跌",
            _decimal((top_position or {}).get("target_weight")),
            _config_decimal(scoring.RESEARCH_PORTFOLIO_STRESS_TOP_POSITION),
            str((top_position or {}).get("ts_code") or ""),
        ),
        _research_stress_row(
            "top_industry",
            "第一大目标行业回撤",
            _decimal(top_industry[1]),
            _config_decimal(scoring.RESEARCH_PORTFOLIO_STRESS_TOP_INDUSTRY),
            str(top_industry[0] or ""),
        ),
        _research_stress_row(
            "liquidity_gap",
            "流动性折价/执行滑点",
            stock_weight,
            _config_decimal(scoring.RESEARCH_PORTFOLIO_STRESS_LIQUIDITY_GAP),
            "用于调仓草案的执行风险预留",
        ),
    ]
    worst = min(scenarios, key=lambda row: _decimal(row.get("loss_pct_of_assets")), default={})
    return {
        "query_version": "research_portfolio_stress_v1",
        "scenarios": scenarios,
        "worst_case": worst,
        "note": "压力测试只用于研究组合预算，不写入真实交易。",
    }

def _research_portfolio_risk_score(violations: list[dict[str, Any]]) -> int:
    points = scoring.RESEARCH_PORTFOLIO_RISK_POINTS
    default_points = points.get("low", 0)
    total = sum(points.get(str(row.get("severity") or "").lower(), default_points) for row in violations)
    return min(scoring.RESEARCH_PORTFOLIO_RISK_SCORE_CAP, total)

def _research_portfolio_risk_level(risk_score: int) -> str:
    if risk_score >= scoring.RESEARCH_PORTFOLIO_RISK_HIGH_CUTOFF:
        return "HIGH"
    if risk_score >= scoring.RESEARCH_PORTFOLIO_RISK_MEDIUM_CUTOFF:
        return "MEDIUM"
    return "LOW"

def _research_stress_row(key: str, label: str, exposed_weight: Decimal, shock: Decimal, note: str) -> dict[str, Any]:
    loss = exposed_weight * shock
    return {
        "scenario": key,
        "label": label,
        "exposed_weight": exposed_weight,
        "shock_pct": shock,
        "loss_pct_of_assets": loss,
        "note": note,
    }

def _append_limit_violation(
    violations: list[dict[str, Any]],
    *,
    type_: str,
    message: str,
    actual: Decimal,
    limit: Decimal,
    severity: str,
    subject: Any | None = None,
) -> None:
    if limit <= 0 or actual <= limit:
        return
    row: dict[str, Any] = {
        "type": type_,
        "severity": severity,
        "message": message,
        "actual": actual,
        "limit": limit,
    }
    if subject:
        row["subject"] = subject
    violations.append(row)

__all__ = ['assess_risk_budget', '_research_portfolio_stress_tests', '_research_portfolio_risk_score', '_research_portfolio_risk_level', '_research_stress_row', '_append_limit_violation']
