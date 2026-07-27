"""Decision thresholds for research, position sizing, and portfolio risk.

FACTOR-GOVERNANCE-002 externalizes downstream position/risk cutoffs that consume
``factor_service`` scores. FACTOR-GOVERNANCE-003 extends this module to the
stock-analysis workflow stance panel. Phase 1 keeps legacy values unchanged;
Phase 2 re-anchors score cutoffs to the post-FACTOR-GOVERNANCE-001 score scale.
"""
from __future__ import annotations

from typing import TypeVar

from src.config.domain_env import env_float, env_int, env_number


_Number = TypeVar("_Number", int, float)


def _env_float(name: str, default: float) -> float:
    return env_float(name, default)


def _env_int(name: str, default: int) -> int:
    return env_int(name, default)


def _env_number(name: str, default: _Number) -> _Number | float:
    return env_number(name, default)  # type: ignore[return-value]


# Stock-analysis source tiers: current defaults priority>=100/80/68/60/35 map
# to announcement/stock_news/market_signal/hot_list/global_news. Source priority
# ordering follows NEWS_EVENT_SYSTEM.md §5 via confidence_engine.SOURCE_PROFILES;
# numeric buckets are legacy workflow heuristics kept externalized.
STOCK_ANALYSIS_SOURCE_TIER_ANNOUNCEMENT_PRIORITY = _env_int("STOCK_ANALYSIS_SOURCE_TIER_ANNOUNCEMENT_PRIORITY", 100)
STOCK_ANALYSIS_SOURCE_TIER_STOCK_NEWS_PRIORITY = _env_int("STOCK_ANALYSIS_SOURCE_TIER_STOCK_NEWS_PRIORITY", 80)
STOCK_ANALYSIS_SOURCE_TIER_MARKET_SIGNAL_PRIORITY = _env_int("STOCK_ANALYSIS_SOURCE_TIER_MARKET_SIGNAL_PRIORITY", 68)
STOCK_ANALYSIS_SOURCE_TIER_HOT_LIST_PRIORITY = _env_int("STOCK_ANALYSIS_SOURCE_TIER_HOT_LIST_PRIORITY", 60)
STOCK_ANALYSIS_SOURCE_TIER_GLOBAL_NEWS_PRIORITY = _env_int("STOCK_ANALYSIS_SOURCE_TIER_GLOBAL_NEWS_PRIORITY", 35)

# Stock-analysis fundamental risk lines: current defaults ROE<5,
# debt/assets>70, gross margin<10, net margin<0. Source legacy report heuristics;
# these do not consume FACTOR-GOVERNANCE-001 scores and are not re-anchored.
STOCK_ANALYSIS_ROE_RISK_CUTOFF = _env_float("STOCK_ANALYSIS_ROE_RISK_CUTOFF", 5.0)
STOCK_ANALYSIS_DEBT_RISK_CUTOFF = _env_float("STOCK_ANALYSIS_DEBT_RISK_CUTOFF", 70.0)
STOCK_ANALYSIS_GROSS_MARGIN_RISK_CUTOFF = _env_float("STOCK_ANALYSIS_GROSS_MARGIN_RISK_CUTOFF", 10.0)
STOCK_ANALYSIS_NET_MARGIN_RISK_CUTOFF = _env_float("STOCK_ANALYSIS_NET_MARGIN_RISK_CUTOFF", 0.0)

# Stock-analysis stance cutoffs: current defaults are FACTOR-GOVERNANCE-003
# Phase 2 re-anchors on the post-001 2026-06-11 all-A-share panel, preserving
# legacy 72/55/40 research-stance selectivity.
STOCK_ANALYSIS_STANCE_ACTIVE_CUTOFF = _env_float("STOCK_ANALYSIS_STANCE_ACTIVE_CUTOFF", 91.031631)
STOCK_ANALYSIS_STANCE_WAIT_CUTOFF = _env_float("STOCK_ANALYSIS_STANCE_WAIT_CUTOFF", 68.35489058)
STOCK_ANALYSIS_STANCE_DEFENSIVE_CUTOFF = _env_float("STOCK_ANALYSIS_STANCE_DEFENSIVE_CUTOFF", 45.37763447)

# Stock-analysis missing-factor gates: current defaults active stance permits at
# most 2 missing factors; confidence is downgraded when missing factors>=3.
# Source legacy count heuristic, independent of score-scale re-anchoring.
STOCK_ANALYSIS_ACTIVE_MISSING_FACTOR_MAX = _env_int("STOCK_ANALYSIS_ACTIVE_MISSING_FACTOR_MAX", 2)
STOCK_ANALYSIS_LOW_CONFIDENCE_MISSING_FACTOR_MIN = _env_int("STOCK_ANALYSIS_LOW_CONFIDENCE_MISSING_FACTOR_MIN", 3)

# Position action score cutoffs: current defaults are FACTOR-GOVERNANCE-002
# Phase 2 re-anchors on the post-001 2026-06-12 all-A-share panel, preserving
# legacy 72/62/42 action selectivity.
POSITION_ADD_COMPOSITE_CUTOFF = _env_float("POSITION_ADD_COMPOSITE_CUTOFF", 78.15928266417346)
POSITION_HOLD_COMPOSITE_CUTOFF = _env_float("POSITION_HOLD_COMPOSITE_CUTOFF", 68.07734585400108)
POSITION_REDUCE_COMPOSITE_CUTOFF = _env_float("POSITION_REDUCE_COMPOSITE_CUTOFF", 46.92898519959983)

# Position factor gates: current defaults re-anchor 001-affected quality,
# momentum, and valuation scores; event score was not rescaled by 001 and
# stays at the legacy zero-hit gate of 70.
POSITION_REDUCE_QUALITY_CUTOFF = _env_float("POSITION_REDUCE_QUALITY_CUTOFF", 55.137113108515855)
POSITION_REDUCE_MOMENTUM_CUTOFF = _env_float("POSITION_REDUCE_MOMENTUM_CUTOFF", 37.457144391267654)
POSITION_WATCH_EVENT_CUTOFF = _env_float("POSITION_WATCH_EVENT_CUTOFF", 70.0)
POSITION_WATCH_VALUATION_CUTOFF = _env_float("POSITION_WATCH_VALUATION_CUTOFF", 69.32923529575638)
POSITION_HOLD_MOMENTUM_CUTOFF = _env_float("POSITION_HOLD_MOMENTUM_CUTOFF", 53.83652226299649)
POSITION_HOLD_QUALITY_CUTOFF = _env_float("POSITION_HOLD_QUALITY_CUTOFF", 65.71455082128382)

# Position policy confidence cutoff: current value 60; confidence is not
# produced by FACTOR-GOVERNANCE-001 score re-scaling, so Phase 2 only keeps it
# externalized/configurable.
POSITION_CONFIDENCE_MIN_SCORE = _env_float("POSITION_CONFIDENCE_MIN_SCORE", 60.0)

# Position target-equity and sizing multipliers: current values are legacy
# sizing heuristics, not factor-score cutoffs, so they stay externalized only.
POSITION_BASE_TARGET_EQUITY = _env_float("POSITION_BASE_TARGET_EQUITY", 0.85)
POSITION_PULLBACK_TARGET_PENALTY = _env_float("POSITION_PULLBACK_TARGET_PENALTY", 0.25)
POSITION_SIDEWAYS_TARGET_PENALTY = _env_float("POSITION_SIDEWAYS_TARGET_PENALTY", 0.10)
POSITION_RISK_HIGH_TARGET_PENALTY = _env_float("POSITION_RISK_HIGH_TARGET_PENALTY", 0.15)
POSITION_RISK_MEDIUM_TARGET_PENALTY = _env_float("POSITION_RISK_MEDIUM_TARGET_PENALTY", 0.08)
POSITION_LOW_CONFIDENCE_TARGET_PENALTY = _env_float("POSITION_LOW_CONFIDENCE_TARGET_PENALTY", 0.10)
POSITION_FACTOR_BREACH_HIGH_COUNT = _env_int("POSITION_FACTOR_BREACH_HIGH_COUNT", 3)
POSITION_FACTOR_BREACH_HIGH_PENALTY = _env_float("POSITION_FACTOR_BREACH_HIGH_PENALTY", 0.12)
POSITION_FACTOR_BREACH_LOW_PENALTY = _env_float("POSITION_FACTOR_BREACH_LOW_PENALTY", 0.06)
POSITION_STRESS_OVER_BUDGET_PENALTY = _env_float("POSITION_STRESS_OVER_BUDGET_PENALTY", 0.12)
POSITION_STRESS_NEAR_BUDGET_RATIO = _env_float("POSITION_STRESS_NEAR_BUDGET_RATIO", 0.75)
POSITION_STRESS_NEAR_BUDGET_PENALTY = _env_float("POSITION_STRESS_NEAR_BUDGET_PENALTY", 0.06)
POSITION_TARGET_EQUITY_MIN = _env_float("POSITION_TARGET_EQUITY_MIN", 0.35)
POSITION_TARGET_EQUITY_MAX = _env_float("POSITION_TARGET_EQUITY_MAX", 0.95)
POSITION_DEFENSIVE_TARGET_CUTOFF = _env_float("POSITION_DEFENSIVE_TARGET_CUTOFF", 0.60)
POSITION_DEFENSIVE_SINGLE_CAP = _env_float("POSITION_DEFENSIVE_SINGLE_CAP", 0.15)
POSITION_DEFENSIVE_INDUSTRY_CAP = _env_float("POSITION_DEFENSIVE_INDUSTRY_CAP", 0.28)
POSITION_MISSING_SCORE_LOW_MULTIPLIER = _env_float("POSITION_MISSING_SCORE_LOW_MULTIPLIER", 0.60)
POSITION_OVER_CAP_REDUCE_LOW_MULTIPLIER = _env_float("POSITION_OVER_CAP_REDUCE_LOW_MULTIPLIER", 0.50)
POSITION_OVER_CAP_REDUCE_HIGH_MULTIPLIER = _env_float("POSITION_OVER_CAP_REDUCE_HIGH_MULTIPLIER", 0.85)
POSITION_OVER_CAP_TARGET_CAP_MULTIPLIER = _env_float("POSITION_OVER_CAP_TARGET_CAP_MULTIPLIER", 0.75)
POSITION_REDUCE_LOW_MULTIPLIER = _env_float("POSITION_REDUCE_LOW_MULTIPLIER", 0.30)
POSITION_REDUCE_HIGH_MULTIPLIER = _env_float("POSITION_REDUCE_HIGH_MULTIPLIER", 0.75)
POSITION_WATCH_LOW_MULTIPLIER = _env_float("POSITION_WATCH_LOW_MULTIPLIER", 0.60)
POSITION_WATCH_HIGH_MULTIPLIER = _env_float("POSITION_WATCH_HIGH_MULTIPLIER", 1.05)
POSITION_DEFAULT_WATCH_MULTIPLIER = _env_float("POSITION_DEFAULT_WATCH_MULTIPLIER", 0.50)
POSITION_HOLD_LOW_MULTIPLIER = _env_float("POSITION_HOLD_LOW_MULTIPLIER", 0.85)
POSITION_HOLD_HIGH_MULTIPLIER = _env_float("POSITION_HOLD_HIGH_MULTIPLIER", 1.15)
POSITION_ADD_TARGET_STEP = _env_float("POSITION_ADD_TARGET_STEP", 0.04)
POSITION_OVER_CAP_BUFFER = _env_float("POSITION_OVER_CAP_BUFFER", 1.05)
POSITION_SCORE_BUDGET_DENOMINATOR = _env_float("POSITION_SCORE_BUDGET_DENOMINATOR", 60.0)
POSITION_SCORE_BUDGET_MIN_MULTIPLIER = _env_float("POSITION_SCORE_BUDGET_MIN_MULTIPLIER", 0.40)
POSITION_SCORE_BUDGET_MAX_MULTIPLIER = _env_float("POSITION_SCORE_BUDGET_MAX_MULTIPLIER", 1.20)
POSITION_MISSING_FACTOR_BUDGET_MULTIPLIER = _env_float("POSITION_MISSING_FACTOR_BUDGET_MULTIPLIER", 0.80)

# Portfolio concentration and industry limits: current values are risk-weight
# limits, not factor-score cutoffs, so Phase 2 keeps them externalized only.
RISK_SINGLE_STOCK_WARN_WEIGHT = _env_float("RISK_SINGLE_STOCK_WARN_WEIGHT", 0.15)
RISK_SINGLE_STOCK_HIGH_WEIGHT = _env_float("RISK_SINGLE_STOCK_HIGH_WEIGHT", 0.20)
RISK_CONCENTRATION_TOP1_FLAG_WEIGHT = _env_float("RISK_CONCENTRATION_TOP1_FLAG_WEIGHT", 0.25)
RISK_TOP3_WARN_WEIGHT = _env_float("RISK_TOP3_WARN_WEIGHT", 0.45)
RISK_TOP3_HIGH_WEIGHT = _env_float("RISK_TOP3_HIGH_WEIGHT", 0.55)
RISK_INDUSTRY_WARN_WEIGHT = _env_float("RISK_INDUSTRY_WARN_WEIGHT", 0.25)
RISK_INDUSTRY_HIGH_WEIGHT = _env_float("RISK_INDUSTRY_HIGH_WEIGHT", 0.35)

# Portfolio weak/strong style cutoffs: current values remain 35/65. These are
# broad style explanation bands, not the budget/action gates re-anchored in
# Phase 2.
RISK_WEAK_FACTOR_SCORE = _env_float("RISK_WEAK_FACTOR_SCORE", 35.0)
RISK_STRONG_STYLE_SCORE = _env_float("RISK_STRONG_STYLE_SCORE", 65.0)
RISK_LOW_FACTOR_COVERAGE_WEIGHT = _env_float("RISK_LOW_FACTOR_COVERAGE_WEIGHT", 0.50)

# Portfolio factor-budget score cutoffs: Phase 2 re-anchors 001-affected
# valuation/quality/growth/leverage/momentum/liquidity scores. Event,
# dividend_adjustment, and data_quality were not rescaled by 001 and keep
# legacy min_score defaults.
RISK_FACTOR_BUDGET_LIMITS: dict[str, dict[str, float | str]] = {
    "valuation": {"min_score": _env_number("RISK_FACTOR_VALUATION_MIN_SCORE", 61.714434802517246), "min_coverage": 0.65, "label": "估值"},
    "quality": {"min_score": _env_number("RISK_FACTOR_QUALITY_MIN_SCORE", 61.10293049773085), "min_coverage": 0.55, "label": "质量"},
    "growth": {"min_score": _env_number("RISK_FACTOR_GROWTH_MIN_SCORE", 48.48495551112149), "min_coverage": 0.50, "label": "成长"},
    "leverage": {"min_score": _env_number("RISK_FACTOR_LEVERAGE_MIN_SCORE", 16.256161087225706), "min_coverage": 0.55, "label": "杠杆"},
    "momentum": {"min_score": _env_number("RISK_FACTOR_MOMENTUM_MIN_SCORE", 50.7516645927452), "min_coverage": 0.65, "label": "动量"},
    "liquidity": {"min_score": _env_number("RISK_FACTOR_LIQUIDITY_MIN_SCORE", 45.35057307079712), "min_coverage": 0.70, "label": "流动性"},
    "event": {"min_score": _env_number("RISK_FACTOR_EVENT_MIN_SCORE", 35), "min_coverage": 0.35, "label": "事件"},
    "dividend_adjustment": {
        "min_score": _env_number("RISK_FACTOR_DIVIDEND_ADJUSTMENT_MIN_SCORE", 45),
        "min_coverage": 0.50,
        "label": "分红除权",
    },
    "data_quality": {"min_score": _env_number("RISK_FACTOR_DATA_QUALITY_MIN_SCORE", 60), "min_coverage": 0.85, "label": "数据质量"},
}

# Stress scenario assumptions: current values are scenario shocks/loss bands,
# not factor-score cutoffs, so Phase 2 keeps them externalized only.
RISK_STRESS_HIGH_LOSS_PCT = _env_float("RISK_STRESS_HIGH_LOSS_PCT", 0.12)
RISK_STRESS_MEDIUM_LOSS_PCT = _env_float("RISK_STRESS_MEDIUM_LOSS_PCT", 0.08)
RISK_MARKET_PULLBACK_SHOCK = _env_float("RISK_MARKET_PULLBACK_SHOCK", -0.12)
RISK_MARKET_NORMAL_SHOCK = _env_float("RISK_MARKET_NORMAL_SHOCK", -0.08)
RISK_TOP_POSITION_SHOCK = _env_float("RISK_TOP_POSITION_SHOCK", -0.15)
RISK_TOP_INDUSTRY_SHOCK = _env_float("RISK_TOP_INDUSTRY_SHOCK", -0.12)
RISK_WEAK_FACTOR_BUCKET_SHOCK = _env_float("RISK_WEAK_FACTOR_BUCKET_SHOCK", -0.10)
RISK_EVENT_SHOCK = _env_float("RISK_EVENT_SHOCK", -0.08)

# Confidence score is derived from data coverage/missing-weight, not from
# FACTOR-GOVERNANCE-001 score scaling. Phase 2 should not re-anchor it.
RISK_CONFIDENCE_HIGH_CUTOFF = _env_float("RISK_CONFIDENCE_HIGH_CUTOFF", 80.0)
RISK_CONFIDENCE_MEDIUM_CUTOFF = _env_float("RISK_CONFIDENCE_MEDIUM_CUTOFF", 60.0)
RISK_CONFIDENCE_MISSING_WEIGHT_PENALTY = _env_float("RISK_CONFIDENCE_MISSING_WEIGHT_PENALTY", 35.0)
RISK_CONFIDENCE_COVERAGE_FLOOR = _env_float("RISK_CONFIDENCE_COVERAGE_FLOOR", 0.70)
RISK_CONFIDENCE_COVERAGE_PENALTY = _env_float("RISK_CONFIDENCE_COVERAGE_PENALTY", 30.0)
