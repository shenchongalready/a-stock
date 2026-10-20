from __future__ import annotations

from src.config import decision_thresholds as thresholds
from src.workflows import stock_analysis_workflow as workflow


def _decision_state(
    composite: float | None,
    *,
    missing: list[str] | None = None,
    risks: list[str] | None = None,
    adjustment_risk: bool = False,
    price_adjusted: bool = True,
) -> dict:
    return {
        "investment_context": {
            "factor_snapshot": {
                "ok": True,
                "data": {
                    "composite_score": composite,
                    "summary": {
                        "missing": missing or [],
                        "top_positive": [],
                        "top_negative": [],
                    },
                    "factors": [],
                },
            },
            "market_regime": {"ok": True, "data": {"market_label": "测试市场", "style_tilts": {}}},
            "price": {
                "current_price": 10,
                "quote_time": "2026-06-16 14:55",
                "distance_to_ma20_pct": 1.2,
                "distance_to_ma60_pct": 3.4,
                "low_20d": 9,
                "high_20d": 12,
            },
            "corporate_actions": {
                "has_price_adjustment_risk": adjustment_risk,
                "price_adjusted": price_adjusted,
            },
        },
        "fundamental_risks": risks or [],
    }


def _field(lines: list[str], label: str) -> str:
    prefix = f"- {label}: "
    return next(line.removeprefix(prefix) for line in lines if line.startswith(prefix))


def _stance_and_confidence(state: dict) -> tuple[str, str]:
    lines = workflow._build_decision_panel(state)
    return _field(lines, "当前立场"), _field(lines, "置信度")


def test_factor_governance_003_stock_analysis_threshold_defaults() -> None:
    assert thresholds.STOCK_ANALYSIS_STANCE_ACTIVE_CUTOFF == 91.031631
    assert thresholds.STOCK_ANALYSIS_STANCE_WAIT_CUTOFF == 68.35489058
    assert thresholds.STOCK_ANALYSIS_STANCE_DEFENSIVE_CUTOFF == 45.37763447
    assert thresholds.STOCK_ANALYSIS_ACTIVE_MISSING_FACTOR_MAX == 2
    assert thresholds.STOCK_ANALYSIS_LOW_CONFIDENCE_MISSING_FACTOR_MIN == 3
    assert thresholds.STOCK_ANALYSIS_ROE_RISK_CUTOFF == 5.0
    assert thresholds.STOCK_ANALYSIS_DEBT_RISK_CUTOFF == 70.0
    assert thresholds.STOCK_ANALYSIS_GROSS_MARGIN_RISK_CUTOFF == 10.0
    assert thresholds.STOCK_ANALYSIS_NET_MARGIN_RISK_CUTOFF == 0.0
    assert thresholds.STOCK_ANALYSIS_SOURCE_TIER_ANNOUNCEMENT_PRIORITY == 100
    assert thresholds.STOCK_ANALYSIS_SOURCE_TIER_STOCK_NEWS_PRIORITY == 80
    assert thresholds.STOCK_ANALYSIS_SOURCE_TIER_MARKET_SIGNAL_PRIORITY == 68
    assert thresholds.STOCK_ANALYSIS_SOURCE_TIER_HOT_LIST_PRIORITY == 60
    assert thresholds.STOCK_ANALYSIS_SOURCE_TIER_GLOBAL_NEWS_PRIORITY == 35


def test_factor_governance_003_decision_panel_stance_golden() -> None:
    active = thresholds.STOCK_ANALYSIS_STANCE_ACTIVE_CUTOFF
    wait = thresholds.STOCK_ANALYSIS_STANCE_WAIT_CUTOFF
    defensive = thresholds.STOCK_ANALYSIS_STANCE_DEFENSIVE_CUTOFF
    cases = [
        (_decision_state(active, missing=["valuation", "quality"]), ("积极跟踪", "中高")),
        (_decision_state(active, missing=["valuation", "quality", "growth"]), ("等待确认", "低")),
        (_decision_state(active - 0.01), ("等待确认", "中")),
        (_decision_state(wait), ("等待确认", "中")),
        (_decision_state(defensive), ("防守观望", "中")),
        (_decision_state(defensive - 0.01), ("规避", "中")),
        (_decision_state(None), ("等待确认", "低")),
        (_decision_state(active, risks=["ROE 偏低: 4.5"]), ("等待确认", "中")),
        (_decision_state(wait, adjustment_risk=True, price_adjusted=False), ("等待确认", "低")),
    ]

    for state, expected in cases:
        assert _stance_and_confidence(state) == expected


def test_factor_governance_003_fundamental_risk_lines_golden() -> None:
    risky = workflow.detect_fundamental_risks_node(
        {
            "financials": [
                {
                    "roe": 4.99,
                    "debt_to_assets": 70.01,
                    "grossprofit_margin": 9.99,
                    "netprofit_margin": -0.01,
                }
            ]
        }
    )
    assert risky["fundamental_risks"] == [
        "ROE 偏低: 4.99",
        "资产负债率偏高: 70.01",
        "毛利率偏低: 9.99",
        "净利率为负: -0.01",
    ]

    boundary = workflow.detect_fundamental_risks_node(
        {
            "financials": [
                {
                    "roe": 5.0,
                    "debt_to_assets": 70.0,
                    "grossprofit_margin": 10.0,
                    "netprofit_margin": 0.0,
                }
            ]
        }
    )
    assert boundary["fundamental_risks"] == []


def test_factor_governance_003_source_tier_golden() -> None:
    assert workflow._source_tier_from_priority(100) == "announcement"
    assert workflow._source_tier_from_priority(80) == "stock_news"
    assert workflow._source_tier_from_priority(68) == "market_signal"
    assert workflow._source_tier_from_priority(60) == "hot_list"
    assert workflow._source_tier_from_priority(35) == "global_news"
    assert workflow._source_tier_from_priority(34) == "unknown"


def test_factor_governance_003_reanchored_stance_distribution_regression() -> None:
    post_scores = (
        [thresholds.STOCK_ANALYSIS_STANCE_ACTIVE_CUTOFF] * 96
        + [thresholds.STOCK_ANALYSIS_STANCE_WAIT_CUTOFF] * 2345
        + [thresholds.STOCK_ANALYSIS_STANCE_DEFENSIVE_CUTOFF] * 2903
        + [thresholds.STOCK_ANALYSIS_STANCE_DEFENSIVE_CUTOFF - 0.01] * 306
    )
    counts = {"积极跟踪": 0, "等待确认": 0, "防守观望": 0, "规避": 0}
    for score in post_scores:
        stance, _confidence = _stance_and_confidence(_decision_state(score))
        counts[stance] += 1

    assert counts == {"积极跟踪": 96, "等待确认": 2345, "防守观望": 2903, "规避": 306}


def test_factor_governance_003_workflow_uses_externalized_thresholds() -> None:
    source = workflow.__loader__.get_source(workflow.__name__)  # type: ignore[union-attr]
    assert "thresholds.STOCK_ANALYSIS_STANCE_ACTIVE_CUTOFF" in source
    assert "thresholds.STOCK_ANALYSIS_ROE_RISK_CUTOFF" in source
    assert "thresholds.STOCK_ANALYSIS_SOURCE_TIER_ANNOUNCEMENT_PRIORITY" in source
