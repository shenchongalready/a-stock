"""Configurable scoring and confidence constants.

CONFIG-GOVERNANCE-001 externalizes remaining deterministic scoring/confidence
tables. Defaults preserve the existing behavior; comments mark values as
heuristic/document-anchored/grounded so future changes require evidence.
"""
from __future__ import annotations

import os
from typing import Any

from src.config.domain_env import env_float, env_int, env_number


def _env_float(name: str, default: float) -> float:
    return env_float(name, default)


def _env_int(name: str, default: int) -> int:
    return env_int(name, default)


def _env_number(name: str, default: int | float) -> int | float:
    return env_number(name, default)


def _profile(source: str, *, priority: int, confidence: float, source_type: str, tier: str, label: str) -> dict[str, Any]:
    prefix = f"CONFIDENCE_SOURCE_{source.upper()}_"
    return {
        "priority": _env_int(f"{prefix}PRIORITY", priority),
        "confidence": _env_float(f"{prefix}CONFIDENCE", confidence),
        "source_type": os.getenv(f"{prefix}TYPE", source_type),
        "tier": os.getenv(f"{prefix}TIER", tier),
        "label": os.getenv(f"{prefix}LABEL", label),
    }


# Confidence source profile table: priority is ordinal and follows
# NEWS_EVENT_SYSTEM.md §5 (announcements > stock news > market signals > global
# news). Confidence values are legacy heuristics, externalized for audit.
CONFIDENCE_SOURCE_PROFILES: dict[str, dict[str, Any]] = {
    "cninfo": _profile("cninfo", priority=100, confidence=0.96, source_type="official_announcement", tier="announcement", label="公告"),
    "eastmoney_stock": _profile("eastmoney_stock", priority=80, confidence=0.82, source_type="stock_news", tier="stock_news", label="个股新闻"),
    "dragon_tiger": _profile("dragon_tiger", priority=78, confidence=0.80, source_type="market_signal", tier="market_signal", label="dragon_tiger"),
    "eastmoney_fund_flow": _profile("eastmoney_fund_flow", priority=74, confidence=0.76, source_type="market_signal", tier="market_signal", label="stock_fund_flow"),
    "eastmoney_capital_layer": _profile(
        "eastmoney_capital_layer",
        priority=72,
        confidence=0.75,
        source_type="market_signal",
        tier="market_signal",
        label="capital_layer",
    ),
    "industry_fund_flow": _profile("industry_fund_flow", priority=68, confidence=0.74, source_type="market_signal", tier="market_signal", label="industry_fund_flow"),
    "ths_hot": _profile("ths_hot", priority=60, confidence=0.72, source_type="hot_list", tier="hot_list", label="热榜"),
    "sina_roll": _profile("sina_roll", priority=45, confidence=0.68, source_type="global_telegraph", tier="global_news", label="全球快讯"),
    "cls": _profile("cls", priority=45, confidence=0.78, source_type="global_telegraph", tier="global_news", label="财联社快讯"),
    "eastmoney_global": _profile("eastmoney_global", priority=40, confidence=0.66, source_type="global_news", tier="global_news", label="全球新闻"),
    # A-4 ⑥:RSS 赛道源中档(高于 GDELT、低于官方公告/个股新闻);GDELT 降为补充源(35→20·低于 RSS)
    "rss_track": _profile("rss_track", priority=38, confidence=0.66, source_type="global_track", tier="global_news", label="赛道RSS"),
    "gdelt": _profile("gdelt", priority=20, confidence=0.64, source_type="global_news", tier="global_news", label="全球新闻"),
    "tushare": _profile("tushare", priority=30, confidence=0.62, source_type="fallback_news", tier="fallback", label="兜底新闻"),
    "manual": _profile("manual", priority=20, confidence=0.55, source_type="manual", tier="manual", label="手动"),
}

# Unknown source fallback: current priority=10/confidence=0.60; source unknown
# heuristic pending calibration.
CONFIDENCE_UNKNOWN_SOURCE_PROFILE = _profile("unknown", priority=10, confidence=0.60, source_type="unknown", tier="unknown", label="未知来源")

# Mapping confidence tiers: current defaults indirect fallback=0.60 and priority
# cutoffs >=100/80/60/35 -> 0.96/0.86/0.74/0.62 else 0.58. Priority ordering
# is document-anchored; scores are heuristics pending calibration.
CONFIDENCE_MAPPING_INDIRECT_DEFAULT = _env_float("CONFIDENCE_MAPPING_INDIRECT_DEFAULT", 0.60)
CONFIDENCE_MAPPING_PRIORITY_ANNOUNCEMENT = _env_int("CONFIDENCE_MAPPING_PRIORITY_ANNOUNCEMENT", 100)
CONFIDENCE_MAPPING_PRIORITY_STOCK_NEWS = _env_int("CONFIDENCE_MAPPING_PRIORITY_STOCK_NEWS", 80)
CONFIDENCE_MAPPING_PRIORITY_MARKET_SIGNAL = _env_int("CONFIDENCE_MAPPING_PRIORITY_MARKET_SIGNAL", 60)
CONFIDENCE_MAPPING_PRIORITY_GLOBAL_NEWS = _env_int("CONFIDENCE_MAPPING_PRIORITY_GLOBAL_NEWS", 35)
CONFIDENCE_MAPPING_SCORE_ANNOUNCEMENT = _env_float("CONFIDENCE_MAPPING_SCORE_ANNOUNCEMENT", 0.96)
CONFIDENCE_MAPPING_SCORE_STOCK_NEWS = _env_float("CONFIDENCE_MAPPING_SCORE_STOCK_NEWS", 0.86)
CONFIDENCE_MAPPING_SCORE_MARKET_SIGNAL = _env_float("CONFIDENCE_MAPPING_SCORE_MARKET_SIGNAL", 0.74)
CONFIDENCE_MAPPING_SCORE_GLOBAL_NEWS = _env_float("CONFIDENCE_MAPPING_SCORE_GLOBAL_NEWS", 0.62)
CONFIDENCE_MAPPING_SCORE_FALLBACK = _env_float("CONFIDENCE_MAPPING_SCORE_FALLBACK", 0.58)
# 修复车C DF-4:topic 扇出候选缺 relation_strength 时的映射置信度默认(原 workflow 内联 or 0.5 无出处;
# 取中性中点·待 C-2 衰减/校准回填;heuristic pending calibration 同上注)
EVENT_TOPIC_MAPPING_DEFAULT_STRENGTH = _env_float("EVENT_TOPIC_MAPPING_DEFAULT_STRENGTH", 0.50)

# Event confidence weighted average: current defaults source/extraction/mapping
# fallbacks=0.60, freshness=0.80, consistency=0.70, neutral market validation=0.50,
# weights source/extraction/mapping/freshness/consistency/market=0.22/0.20/0.24/0.12/0.12/0.10.
# Source is the event pipeline design; concrete weights are heuristics pending calibration.
CONFIDENCE_SCORE_DEFAULT = _env_float("CONFIDENCE_SCORE_DEFAULT", 0.60)
CONFIDENCE_FRESHNESS_DEFAULT = _env_float("CONFIDENCE_FRESHNESS_DEFAULT", 0.80)
CONFIDENCE_CONSISTENCY_DEFAULT = _env_float("CONFIDENCE_CONSISTENCY_DEFAULT", 0.70)
CONFIDENCE_MARKET_VALIDATION_NEUTRAL = _env_float("CONFIDENCE_MARKET_VALIDATION_NEUTRAL", 0.50)
CONFIDENCE_WEIGHTS: dict[str, float] = {
    "source": _env_float("CONFIDENCE_WEIGHT_SOURCE", 0.22),
    "extraction": _env_float("CONFIDENCE_WEIGHT_EXTRACTION", 0.20),
    "mapping": _env_float("CONFIDENCE_WEIGHT_MAPPING", 0.24),
    "freshness": _env_float("CONFIDENCE_WEIGHT_FRESHNESS", 0.12),
    "consistency": _env_float("CONFIDENCE_WEIGHT_CONSISTENCY", 0.12),
    "market_validation": _env_float("CONFIDENCE_WEIGHT_MARKET_VALIDATION", 0.10),
}

# Market-regime base factor weights: current defaults sum to 1 and are legacy
# factor-service heuristics; not score-scale cutoffs.
MARKET_REGIME_BASE_FACTOR_WEIGHTS: dict[str, float] = {
    "valuation": _env_float("MARKET_REGIME_WEIGHT_VALUATION", 0.16),
    "quality": _env_float("MARKET_REGIME_WEIGHT_QUALITY", 0.16),
    "growth": _env_float("MARKET_REGIME_WEIGHT_GROWTH", 0.14),
    "leverage": _env_float("MARKET_REGIME_WEIGHT_LEVERAGE", 0.10),
    "momentum": _env_float("MARKET_REGIME_WEIGHT_MOMENTUM", 0.16),
    "liquidity": _env_float("MARKET_REGIME_WEIGHT_LIQUIDITY", 0.08),
    "event": _env_float("MARKET_REGIME_WEIGHT_EVENT", 0.10),
    "dividend_adjustment": _env_float("MARKET_REGIME_WEIGHT_DIVIDEND_ADJUSTMENT", 0.05),
    "data_quality": _env_float("MARKET_REGIME_WEIGHT_DATA_QUALITY", 0.05),
}

# FACTOR-SCIENCE-001 FS-2/increment-1a governance: 5.5y research with
# value-confirmed deduplication, BH-FDR, and a fair economic-dimension gate
# produced no admissible evidence to overturn the composite economic prior.
# Keep production weights unchanged and label them as validated economic priors,
# not as automatically data-derived weights.
FACTOR_SCIENCE_ADMISSION_EVIDENCE_PATH = (
    "resources/governance/"
    "factor-science-001-increment-1a-dedup-admission-20260622100218.json"
)
MARKET_REGIME_BASE_FACTOR_WEIGHT_EVIDENCE_STATUS = "validated_economic_prior"
MARKET_REGIME_BASE_FACTOR_WEIGHT_EVIDENCE: dict[str, dict[str, Any]] = {
    key: {
        "evidence_status": MARKET_REGIME_BASE_FACTOR_WEIGHT_EVIDENCE_STATUS,
        "evidence_source": FACTOR_SCIENCE_ADMISSION_EVIDENCE_PATH,
        "fs2_decision": "preserve_economic_prior_weight",
        "diagnostic_note": "liquidity showed a light-gate diagnostic signal only; no production tilt applied",
    }
    for key in MARKET_REGIME_BASE_FACTOR_WEIGHTS
}

# FS-1b's 11 admitted alpha factors were duplicate-contaminated. After
# increment-1a value-confirmed deduplication, no zoo factor passes BH-FDR, so
# the research watchlist is intentionally empty and production weights stay 0.
FACTOR_SCIENCE_RESEARCH_ALPHA_WATCHLIST: tuple[dict[str, Any], ...] = ()

# FACTOR-SCIENCE-001 FS-3 transparent predictive-evidence display. These
# values are copied from the reviewed increment-1a audit so request hot paths do
# not read audit JSON or rerun evaluation. They are diagnostic evidence only:
# weak/failed gates must stay visible and must not be presented as validated
# predictive power.
FACTOR_SCIENCE_PREDICTIVE_EVIDENCE_GENERATED_AT = "2026-06-22T10:02:19"
FACTOR_SCIENCE_PREDICTIVE_EVIDENCE_SOURCE = {
    "audit_path": FACTOR_SCIENCE_ADMISSION_EVIDENCE_PATH,
    "source_evidence": (
        "resources/governance/"
        "factor-science-001-fs-prep-1-calibration-20260621230830.json"
    ),
    "method": "deduplicated_factor_admission_with_bh_fdr_and_composite_light_gate",
    "generated_at": FACTOR_SCIENCE_PREDICTIVE_EVIDENCE_GENERATED_AT,
}
FACTOR_SCIENCE_LIQUIDITY_EMERGING_SIGNAL = {
    "factor_key": "liquidity",
    "status": "diagnostic_emerging_signal",
    "production_effect": "none",
    "reason": "light_gate_pass_diagnostic_only; no production tilt and no weight change",
}
FACTOR_SCIENCE_COMPOSITE_DIMENSION_EVIDENCE: dict[str, dict[str, Any]] = {
    "valuation": {
        "oos_rank_ic": -0.0156286,
        "icir": -0.9088939322137651,
        "coverage": 0.9461987046840988,
        "oos_measured_windows": 5,
        "light_gate": {
            "status": "fail",
            "reason": "gate2_is_oos_sign_mismatch_or_nonpositive_icir;gate3_rolling_less_than_2_of_3_oos_windows_same_sign;gate4_cost_adjusted_spread<=0",
        },
    },
    "quality": {
        "oos_rank_ic": 0.0080686,
        "icir": 0.5424238174922453,
        "coverage": 0.9461987046840988,
        "oos_measured_windows": 5,
        "light_gate": {"status": "fail", "reason": "gate4_cost_adjusted_spread<=0"},
    },
    "growth": {
        "oos_rank_ic": 0.0200642,
        "icir": -1.4556051136764414,
        "coverage": 0.9461987046840988,
        "oos_measured_windows": 5,
        "light_gate": {
            "status": "fail",
            "reason": "gate2_is_oos_sign_mismatch_or_nonpositive_icir;gate3_rolling_less_than_2_of_3_oos_windows_same_sign",
        },
    },
    "leverage": {
        "oos_rank_ic": -0.0016302,
        "icir": -0.20029566009714167,
        "coverage": 0.9461987046840988,
        "oos_measured_windows": 5,
        "light_gate": {
            "status": "fail",
            "reason": "gate2_is_oos_sign_mismatch_or_nonpositive_icir;gate3_rolling_less_than_2_of_3_oos_windows_same_sign;gate4_cost_adjusted_spread<=0",
        },
    },
    "momentum": {
        "oos_rank_ic": -0.008848400000000001,
        "icir": 0.205678822645292,
        "coverage": 0.9461987046840988,
        "oos_measured_windows": 5,
        "light_gate": {"status": "fail", "reason": "gate3_rolling_less_than_2_of_3_oos_windows_same_sign"},
    },
    "liquidity": {
        "oos_rank_ic": 0.0432316,
        "icir": 1.687687619443511,
        "coverage": 0.9461987046840988,
        "oos_measured_windows": 5,
        "light_gate": {"status": "pass", "reason": "light_gate_pass_diagnostic_only"},
    },
    "event": {
        "oos_rank_ic": None,
        "icir": None,
        "coverage": 0.9461987046840988,
        "oos_measured_windows": 0,
        "light_gate": {
            "status": "fail",
            "reason": "gate2_missing_is_direction;gate3_rolling_less_than_2_of_3_oos_windows_same_sign;gate4_missing_turnover_or_spread",
        },
    },
    "dividend_adjustment": {
        "oos_rank_ic": None,
        "icir": None,
        "coverage": 0.9461987046840988,
        "oos_measured_windows": 0,
        "light_gate": {
            "status": "fail",
            "reason": "gate2_missing_is_direction;gate3_rolling_less_than_2_of_3_oos_windows_same_sign;gate4_missing_turnover_or_spread",
        },
    },
    "data_quality": {
        "oos_rank_ic": None,
        "icir": None,
        "coverage": 0.9461987046840988,
        "oos_measured_windows": 0,
        "light_gate": {
            "status": "fail",
            "reason": "gate2_missing_is_direction;gate3_rolling_less_than_2_of_3_oos_windows_same_sign;gate4_missing_turnover_or_spread",
        },
    },
}
MARKET_REGIME_MIN_WEIGHT = _env_float("MARKET_REGIME_MIN_WEIGHT", 0.01)
# Market phase thresholds: 20/60-day windows are market-practice conventions;
# return and up-ratio cutoffs are legacy heuristics pending calibration.
MARKET_REGIME_RISK_ON_MEAN20 = _env_float("MARKET_REGIME_RISK_ON_MEAN20", 3.0)
MARKET_REGIME_RISK_ON_MEAN60 = _env_float("MARKET_REGIME_RISK_ON_MEAN60", 5.0)
MARKET_REGIME_RISK_ON_UP_RATIO = _env_float("MARKET_REGIME_RISK_ON_UP_RATIO", 0.55)
MARKET_REGIME_RISK_OFF_MEAN20 = _env_float("MARKET_REGIME_RISK_OFF_MEAN20", -3.0)
MARKET_REGIME_RISK_OFF_MEAN60 = _env_float("MARKET_REGIME_RISK_OFF_MEAN60", -5.0)
MARKET_REGIME_RISK_OFF_UP_RATIO = _env_float("MARKET_REGIME_RISK_OFF_UP_RATIO", 0.45)
MARKET_REGIME_REBOUND_MEAN20 = _env_float("MARKET_REGIME_REBOUND_MEAN20", 1.0)
MARKET_REGIME_PULLBACK_MEAN20 = _env_float("MARKET_REGIME_PULLBACK_MEAN20", -1.0)
MARKET_REGIME_STYLE_SPREAD_CUTOFF = _env_float("MARKET_REGIME_STYLE_SPREAD_CUTOFF", 2.0)
MARKET_REGIME_RISK_PHASE_POSITIVE_TILT = _env_float("MARKET_REGIME_RISK_PHASE_POSITIVE_TILT", 0.025)
MARKET_REGIME_RISK_PHASE_NEGATIVE_TILT = _env_float("MARKET_REGIME_RISK_PHASE_NEGATIVE_TILT", -0.015)
MARKET_REGIME_SIZE_STYLE_TILT = _env_float("MARKET_REGIME_SIZE_STYLE_TILT", 0.01)
MARKET_REGIME_VALUE_STYLE_TILT = _env_float("MARKET_REGIME_VALUE_STYLE_TILT", 0.015)
MARKET_REGIME_GROWTH_STYLE_TILT = _env_float("MARKET_REGIME_GROWTH_STYLE_TILT", 0.015)
MARKET_REGIME_RESOURCE_STYLE_TILT = _env_float("MARKET_REGIME_RESOURCE_STYLE_TILT", 0.01)
MARKET_REGIME_DEFENSIVE_STYLE_TILT = _env_float("MARKET_REGIME_DEFENSIVE_STYLE_TILT", 0.01)

# Analytics trend/risk scoring: current values are display risk heuristics,
# not grounded trading cutoffs; externalized with no calibration in this task.
ANALYTICS_TREND_FLAT_RELATIVE_THRESHOLD = _env_float("ANALYTICS_TREND_FLAT_RELATIVE_THRESHOLD", 0.02)
ANALYTICS_TREND_FLAT_EPSILON = _env_float("ANALYTICS_TREND_FLAT_EPSILON", 0.000001)
ANALYTICS_ROE_HIGH_RISK_CUTOFF = _env_float("ANALYTICS_ROE_HIGH_RISK_CUTOFF", 5.0)
ANALYTICS_ROE_MEDIUM_RISK_CUTOFF = _env_float("ANALYTICS_ROE_MEDIUM_RISK_CUTOFF", 10.0)
ANALYTICS_ROE_HIGH_RISK_DELTA = _env_number("ANALYTICS_ROE_HIGH_RISK_DELTA", 12)
ANALYTICS_ROE_MEDIUM_RISK_DELTA = _env_number("ANALYTICS_ROE_MEDIUM_RISK_DELTA", 4)
ANALYTICS_ROE_MISSING_DELTA = _env_number("ANALYTICS_ROE_MISSING_DELTA", 5)
ANALYTICS_DEBT_RISK_CUTOFF = _env_float("ANALYTICS_DEBT_RISK_CUTOFF", 70.0)
ANALYTICS_DEBT_RISK_DELTA = _env_number("ANALYTICS_DEBT_RISK_DELTA", 10)
ANALYTICS_NET_MARGIN_RISK_CUTOFF = _env_float("ANALYTICS_NET_MARGIN_RISK_CUTOFF", 0.0)
ANALYTICS_NET_MARGIN_RISK_DELTA = _env_number("ANALYTICS_NET_MARGIN_RISK_DELTA", 12)
ANALYTICS_GROSS_MARGIN_RISK_CUTOFF = _env_float("ANALYTICS_GROSS_MARGIN_RISK_CUTOFF", 10.0)
ANALYTICS_GROSS_MARGIN_RISK_DELTA = _env_number("ANALYTICS_GROSS_MARGIN_RISK_DELTA", 6)
ANALYTICS_ROE_DOWNTREND_DELTA = _env_number("ANALYTICS_ROE_DOWNTREND_DELTA", 5)
ANALYTICS_PE_HIGH_PERCENTILE = _env_float("ANALYTICS_PE_HIGH_PERCENTILE", 0.90)
ANALYTICS_PE_MEDIUM_PERCENTILE = _env_float("ANALYTICS_PE_MEDIUM_PERCENTILE", 0.75)
ANALYTICS_PE_HIGH_DELTA = _env_number("ANALYTICS_PE_HIGH_DELTA", 15)
ANALYTICS_PE_MEDIUM_DELTA = _env_number("ANALYTICS_PE_MEDIUM_DELTA", 8)
ANALYTICS_PB_HIGH_PERCENTILE = _env_float("ANALYTICS_PB_HIGH_PERCENTILE", 0.90)
ANALYTICS_PB_MEDIUM_PERCENTILE = _env_float("ANALYTICS_PB_MEDIUM_PERCENTILE", 0.75)
ANALYTICS_PB_HIGH_DELTA = _env_number("ANALYTICS_PB_HIGH_DELTA", 10)
ANALYTICS_PB_MEDIUM_DELTA = _env_number("ANALYTICS_PB_MEDIUM_DELTA", 5)
ANALYTICS_MISSING_FINANCIAL_DELTA = _env_number("ANALYTICS_MISSING_FINANCIAL_DELTA", 10)
ANALYTICS_MISSING_VALUATION_DELTA = _env_number("ANALYTICS_MISSING_VALUATION_DELTA", 10)
ANALYTICS_MAX_RISK_SCORE = _env_float("ANALYTICS_MAX_RISK_SCORE", 100.0)
ANALYTICS_GRADE_LOW_CUTOFF = _env_float("ANALYTICS_GRADE_LOW_CUTOFF", 25.0)
ANALYTICS_GRADE_MEDIUM_CUTOFF = _env_float("ANALYTICS_GRADE_MEDIUM_CUTOFF", 50.0)
ANALYTICS_GRADE_HIGH_CUTOFF = _env_float("ANALYTICS_GRADE_HIGH_CUTOFF", 75.0)

# Event extractor confidence tables: source priority ordering mirrors
# confidence_engine; numbers are extraction heuristics pending calibration.
EVENT_EXTRACTOR_DIRECT_CONFIDENCE: dict[str, float] = {
    "cninfo": _env_float("EVENT_EXTRACTOR_DIRECT_CONFIDENCE_CNINFO", 0.88),
    "eastmoney_stock": _env_float("EVENT_EXTRACTOR_DIRECT_CONFIDENCE_EASTMONEY_STOCK", 0.84),
    "dragon_tiger": _env_float("EVENT_EXTRACTOR_DIRECT_CONFIDENCE_DRAGON_TIGER", 0.82),
    "eastmoney_fund_flow": _env_float("EVENT_EXTRACTOR_DIRECT_CONFIDENCE_EASTMONEY_FUND_FLOW", 0.82),
    "eastmoney_capital_layer": _env_float("EVENT_EXTRACTOR_DIRECT_CONFIDENCE_EASTMONEY_CAPITAL_LAYER", 0.82),
    "ths_hot": _env_float("EVENT_EXTRACTOR_DIRECT_CONFIDENCE_THS_HOT", 0.76),
}
EVENT_EXTRACTOR_DIRECT_DEFAULT_CONFIDENCE = _env_float("EVENT_EXTRACTOR_DIRECT_DEFAULT_CONFIDENCE", 0.70)
EVENT_EXTRACTOR_INDIRECT_CONFIDENCE: dict[str, float] = {
    "cninfo": _env_float("EVENT_EXTRACTOR_INDIRECT_CONFIDENCE_CNINFO", 0.80),
    "eastmoney_stock": _env_float("EVENT_EXTRACTOR_INDIRECT_CONFIDENCE_EASTMONEY_STOCK", 0.74),
    "dragon_tiger": _env_float("EVENT_EXTRACTOR_INDIRECT_CONFIDENCE_DRAGON_TIGER", 0.72),
    "eastmoney_fund_flow": _env_float("EVENT_EXTRACTOR_INDIRECT_CONFIDENCE_EASTMONEY_FUND_FLOW", 0.72),
    "eastmoney_capital_layer": _env_float("EVENT_EXTRACTOR_INDIRECT_CONFIDENCE_EASTMONEY_CAPITAL_LAYER", 0.72),
    "industry_fund_flow": _env_float("EVENT_EXTRACTOR_INDIRECT_CONFIDENCE_INDUSTRY_FUND_FLOW", 0.72),
    "ths_hot": _env_float("EVENT_EXTRACTOR_INDIRECT_CONFIDENCE_THS_HOT", 0.68),
}
EVENT_EXTRACTOR_INDIRECT_DEFAULT_CONFIDENCE = _env_float("EVENT_EXTRACTOR_INDIRECT_DEFAULT_CONFIDENCE", 0.64)
EVENT_EXTRACTOR_DIRECT_MAPPING_CONFIDENCE = _env_float("EVENT_EXTRACTOR_DIRECT_MAPPING_CONFIDENCE", 0.85)
EVENT_EXTRACTOR_INDIRECT_MAPPING_CONFIDENCE = _env_float("EVENT_EXTRACTOR_INDIRECT_MAPPING_CONFIDENCE", 0.70)
EVENT_EXTRACTOR_ENTITY_CONFIDENCE = _env_float("EVENT_EXTRACTOR_ENTITY_CONFIDENCE", 0.70)

# Event-factor validation verdict scores: current mapping is heuristic feedback
# scoring for validated events. GROUNDED strong-negative effectiveness lines
# remain in event_factor_service and are not recalibrated here.
EVENT_FACTOR_VERDICT_SCORES: dict[str, float] = {
    "confirmed": _env_float("EVENT_FACTOR_VERDICT_CONFIRMED_SCORE", 0.78),
    "contradicted": _env_float("EVENT_FACTOR_VERDICT_CONTRADICTED_SCORE", 0.30),
    "price_reacted": _env_float("EVENT_FACTOR_VERDICT_PRICE_REACTED_SCORE", 0.68),
    "weak_reaction": _env_float("EVENT_FACTOR_VERDICT_WEAK_REACTION_SCORE", 0.56),
    "neutral": _env_float("EVENT_FACTOR_VERDICT_NEUTRAL_SCORE", 0.50),
}
# Event-factor effectiveness helpers: sample sufficiency, historical-effective
# line, and decay labels are heuristics pending calibration. The strong-negative
# line stays grounded/inline in event_factor_service per EVENT-SEVERITY-001.
EVENT_FACTOR_MIN_VALIDATED_SAMPLES = _env_int("EVENT_FACTOR_MIN_VALIDATED_SAMPLES", 5)
EVENT_FACTOR_EFFECTIVE_WIN_RATE = _env_float("EVENT_FACTOR_EFFECTIVE_WIN_RATE", 0.50)
EVENT_FACTOR_EFFECTIVE_AVG_SCORE = _env_float("EVENT_FACTOR_EFFECTIVE_AVG_SCORE", 0.65)
EVENT_FACTOR_EFFECTIVE_MIN_T5_RETURN = _env_float("EVENT_FACTOR_EFFECTIVE_MIN_T5_RETURN", 0.0)
EVENT_FACTOR_DECAY_CONTINUATION_CUTOFF = _env_float("EVENT_FACTOR_DECAY_CONTINUATION_CUTOFF", 1.0)
EVENT_FACTOR_DECAY_WEAKENING_CUTOFF = _env_float("EVENT_FACTOR_DECAY_WEAKENING_CUTOFF", -1.0)

# CONFIG-GOVERNANCE-002 audit-gap sweep. Defaults below preserve legacy values
# exactly; every value is heuristic pending future calibration unless marked
# GROUNDED in the consuming service.

# Market-validation confidence feedback: verdict scores and post-validation
# confidence deltas are legacy heuristics. Event-study return cutoffs stay
# inline/GROUNDED in market_validator_service.
EVENT_VALIDATION_VERDICT_SCORES: dict[str, float] = {
    "confirmed": _env_float("EVENT_VALIDATION_VERDICT_CONFIRMED_SCORE", 0.78),
    "contradicted": _env_float("EVENT_VALIDATION_VERDICT_CONTRADICTED_SCORE", 0.30),
    "price_reacted": _env_float("EVENT_VALIDATION_VERDICT_PRICE_REACTED_SCORE", 0.68),
    "weak_reaction": _env_float("EVENT_VALIDATION_VERDICT_WEAK_REACTION_SCORE", 0.56),
    "neutral": _env_float("EVENT_VALIDATION_VERDICT_NEUTRAL_SCORE", 0.50),
}
EVENT_VALIDATION_CONFIDENCE_BASE = _env_float("EVENT_VALIDATION_CONFIDENCE_BASE", 0.60)
EVENT_VALIDATION_CONFIDENCE_DELTAS: dict[str, float] = {
    "confirmed": _env_float("EVENT_VALIDATION_CONFIRMED_DELTA", 0.05),
    "price_reacted": _env_float("EVENT_VALIDATION_PRICE_REACTED_DELTA", 0.03),
    "weak_reaction": _env_float("EVENT_VALIDATION_WEAK_REACTION_DELTA", 0.01),
    "contradicted": _env_float("EVENT_VALIDATION_CONTRADICTED_DELTA", -0.06),
    "neutral": _env_float("EVENT_VALIDATION_NEUTRAL_DELTA", 0.0),
}

# Research-conclusion gates: current rank-IC/hit/spread lines and event-weight
# blend are report explanation heuristics, not a trading model.
RESEARCH_CONCLUSION_MIN_DATES = _env_int("RESEARCH_CONCLUSION_MIN_DATES", 20)
RESEARCH_CONCLUSION_RANK_IC_EFFECTIVE_MIN = _env_float("RESEARCH_CONCLUSION_RANK_IC_EFFECTIVE_MIN", 0.03)
RESEARCH_CONCLUSION_HIT_EFFECTIVE_MIN = _env_float("RESEARCH_CONCLUSION_HIT_EFFECTIVE_MIN", 0.52)
RESEARCH_CONCLUSION_SPREAD_EFFECTIVE_MIN = _env_float("RESEARCH_CONCLUSION_SPREAD_EFFECTIVE_MIN", 0.0)
RESEARCH_CONCLUSION_RANK_IC_REVERSE_MAX = _env_float("RESEARCH_CONCLUSION_RANK_IC_REVERSE_MAX", -0.03)
RESEARCH_CONCLUSION_SPREAD_REVERSE_MAX = _env_float("RESEARCH_CONCLUSION_SPREAD_REVERSE_MAX", 0.0)
RESEARCH_CONCLUSION_POS_RATIO_WEAK_MAX = _env_float("RESEARCH_CONCLUSION_POS_RATIO_WEAK_MAX", 0.45)
RESEARCH_EVENT_WEIGHT_WIN_RATE_BASELINE = _env_float("RESEARCH_EVENT_WEIGHT_WIN_RATE_BASELINE", 0.50)
RESEARCH_EVENT_WEIGHT_WIN_RATE_MULTIPLIER = _env_float("RESEARCH_EVENT_WEIGHT_WIN_RATE_MULTIPLIER", 0.40)
RESEARCH_EVENT_WEIGHT_T5_DIVISOR = _env_float("RESEARCH_EVENT_WEIGHT_T5_DIVISOR", 100.0)
RESEARCH_EVENT_WEIGHT_T5_CLAMP = _env_float("RESEARCH_EVENT_WEIGHT_T5_CLAMP", 0.10)

# Report-readiness score penalties and grade bands: current values are
# user-visible readiness heuristics for report generation triage.
REPORT_READINESS_BLOCKING_PENALTY = _env_float("REPORT_READINESS_BLOCKING_PENALTY", 10.0)
REPORT_READINESS_WARNING_PENALTY = _env_float("REPORT_READINESS_WARNING_PENALTY", 3.0)
REPORT_READINESS_WARNING_PENALTY_CAP = _env_float("REPORT_READINESS_WARNING_PENALTY_CAP", 15.0)
REPORT_READINESS_MISSING_FACTOR_PENALTY = _env_float("REPORT_READINESS_MISSING_FACTOR_PENALTY", 4.0)
REPORT_READINESS_MISSING_FACTOR_PENALTY_CAP = _env_float("REPORT_READINESS_MISSING_FACTOR_PENALTY_CAP", 16.0)
REPORT_READINESS_EVENT_SAMPLE_MIN = _env_int("REPORT_READINESS_EVENT_SAMPLE_MIN", 5)
REPORT_READINESS_EVENT_SAMPLE_PENALTY = _env_float("REPORT_READINESS_EVENT_SAMPLE_PENALTY", 5.0)
REPORT_READINESS_SCORE_MIN = _env_float("REPORT_READINESS_SCORE_MIN", 0.0)
REPORT_READINESS_SCORE_MAX = _env_float("REPORT_READINESS_SCORE_MAX", 100.0)
REPORT_READINESS_READY_CUTOFF = _env_float("REPORT_READINESS_READY_CUTOFF", 85.0)
REPORT_READINESS_USABLE_CUTOFF = _env_float("REPORT_READINESS_USABLE_CUTOFF", 70.0)
REPORT_READINESS_WEAK_CUTOFF = _env_float("REPORT_READINESS_WEAK_CUTOFF", 50.0)

# Research-portfolio audit risk bands: risk-point mapping and HHI/stress
# scenario defaults are research portfolio budget heuristics. Lot sizes and
# minimum trade amounts remain mechanical parameters in the service.
RESEARCH_PORTFOLIO_CONCENTRATION_HHI_WARN = _env_float("RESEARCH_PORTFOLIO_CONCENTRATION_HHI_WARN", 0.18)
RESEARCH_PORTFOLIO_RISK_POINTS: dict[str, int] = {
    "high": _env_int("RESEARCH_PORTFOLIO_RISK_POINTS_HIGH", 30),
    "medium": _env_int("RESEARCH_PORTFOLIO_RISK_POINTS_MEDIUM", 15),
    "low": _env_int("RESEARCH_PORTFOLIO_RISK_POINTS_LOW", 5),
}
RESEARCH_PORTFOLIO_RISK_SCORE_CAP = _env_int("RESEARCH_PORTFOLIO_RISK_SCORE_CAP", 100)
RESEARCH_PORTFOLIO_RISK_HIGH_CUTOFF = _env_int("RESEARCH_PORTFOLIO_RISK_HIGH_CUTOFF", 60)
RESEARCH_PORTFOLIO_RISK_MEDIUM_CUTOFF = _env_int("RESEARCH_PORTFOLIO_RISK_MEDIUM_CUTOFF", 30)
RESEARCH_PORTFOLIO_CONFIDENCE_MIN = _env_float("RESEARCH_PORTFOLIO_CONFIDENCE_MIN", 0.0)
RESEARCH_PORTFOLIO_CONFIDENCE_MAX = _env_float("RESEARCH_PORTFOLIO_CONFIDENCE_MAX", 1.0)
RESEARCH_PORTFOLIO_STRESS_MARKET_SYSTEMIC = _env_float("RESEARCH_PORTFOLIO_STRESS_MARKET_SYSTEMIC", -0.08)
RESEARCH_PORTFOLIO_STRESS_TOP_POSITION = _env_float("RESEARCH_PORTFOLIO_STRESS_TOP_POSITION", -0.15)
RESEARCH_PORTFOLIO_STRESS_TOP_INDUSTRY = _env_float("RESEARCH_PORTFOLIO_STRESS_TOP_INDUSTRY", -0.12)
RESEARCH_PORTFOLIO_STRESS_LIQUIDITY_GAP = _env_float("RESEARCH_PORTFOLIO_STRESS_LIQUIDITY_GAP", -0.02)

# Announcement parsing value score: current keyword points, recency bonuses,
# and value-tier bands are legacy prioritization heuristics for deep parsing.
ANNOUNCEMENT_METRICS_PRESENT_SCORE = _env_int("ANNOUNCEMENT_METRICS_PRESENT_SCORE", 10)
ANNOUNCEMENT_RECENT_30D_BONUS = _env_int("ANNOUNCEMENT_RECENT_30D_BONUS", 25)
ANNOUNCEMENT_RECENT_WINDOW_BONUS = _env_int("ANNOUNCEMENT_RECENT_WINDOW_BONUS", 15)
ANNOUNCEMENT_SPECIAL_TYPE_BONUS = _env_int("ANNOUNCEMENT_SPECIAL_TYPE_BONUS", 10)
ANNOUNCEMENT_VALUE_SCORE_FLOOR = _env_int("ANNOUNCEMENT_VALUE_SCORE_FLOOR", 0)
ANNOUNCEMENT_VALUE_TIER_HIGH_CUTOFF = _env_int("ANNOUNCEMENT_VALUE_TIER_HIGH_CUTOFF", 70)
ANNOUNCEMENT_VALUE_TIER_MEDIUM_CUTOFF = _env_int("ANNOUNCEMENT_VALUE_TIER_MEDIUM_CUTOFF", 40)

# Eastmoney research consensus and metric-record ranking: current values are
# extraction confidence/ranking heuristics for broker report aggregation.
EASTMONEY_RESEARCH_POSITIVE_MIN_SHARE = _env_float("EASTMONEY_RESEARCH_POSITIVE_MIN_SHARE", 0.35)
EASTMONEY_RESEARCH_CONFIDENCE_BASE = _env_float("EASTMONEY_RESEARCH_CONFIDENCE_BASE", 0.35)
EASTMONEY_RESEARCH_CONFIDENCE_MAX = _env_float("EASTMONEY_RESEARCH_CONFIDENCE_MAX", 0.85)
EASTMONEY_RESEARCH_ITEM_CONFIDENCE_STEP = _env_float("EASTMONEY_RESEARCH_ITEM_CONFIDENCE_STEP", 0.02)
EASTMONEY_RESEARCH_ITEM_CONFIDENCE_CAP = _env_int("EASTMONEY_RESEARCH_ITEM_CONFIDENCE_CAP", 20)
EASTMONEY_RESEARCH_ORG_CONFIDENCE_STEP = _env_float("EASTMONEY_RESEARCH_ORG_CONFIDENCE_STEP", 0.025)
EASTMONEY_RESEARCH_ORG_CONFIDENCE_CAP = _env_int("EASTMONEY_RESEARCH_ORG_CONFIDENCE_CAP", 8)
EASTMONEY_RESEARCH_DIRECTION_CONFIDENCE_BONUS = _env_float("EASTMONEY_RESEARCH_DIRECTION_CONFIDENCE_BONUS", 0.05)
EASTMONEY_RESEARCH_METRIC_FORECAST_SCORE = _env_int("EASTMONEY_RESEARCH_METRIC_FORECAST_SCORE", 4)
EASTMONEY_RESEARCH_METRIC_YEAR_SCORE = _env_int("EASTMONEY_RESEARCH_METRIC_YEAR_SCORE", 2)
EASTMONEY_RESEARCH_METRIC_YEAR_RANGE_SCORE = _env_int("EASTMONEY_RESEARCH_METRIC_YEAR_RANGE_SCORE", 2)
EASTMONEY_RESEARCH_METRIC_YTD_PENALTY = _env_int("EASTMONEY_RESEARCH_METRIC_YTD_PENALTY", -3)
EASTMONEY_RESEARCH_METRIC_TINY_PROFIT_PENALTY = _env_int("EASTMONEY_RESEARCH_METRIC_TINY_PROFIT_PENALTY", -2)
EASTMONEY_RESEARCH_TINY_PROFIT_ABS_MAX = _env_float("EASTMONEY_RESEARCH_TINY_PROFIT_ABS_MAX", 1.0)

# Capital-layer structured signal confidence: current values are display
# confidence heuristics for a local summary, separate from market-signal gates.
CAPITAL_LAYER_MARGIN_DIRECTION_CUTOFF = _env_float("CAPITAL_LAYER_MARGIN_DIRECTION_CUTOFF", 1.0)
CAPITAL_LAYER_CONFIDENCE_BASE = _env_float("CAPITAL_LAYER_CONFIDENCE_BASE", 0.35)
CAPITAL_LAYER_CONFIDENCE_CAP = _env_float("CAPITAL_LAYER_CONFIDENCE_CAP", 0.45)
CAPITAL_LAYER_CONFIDENCE_SIGNAL_STEP = _env_float("CAPITAL_LAYER_CONFIDENCE_SIGNAL_STEP", 0.08)

# Factor-history summary effectiveness labels: current day count and spread
# positivity bands are historical diagnostics heuristics.
FACTOR_HISTORY_EFFECTIVE_MIN_DAYS = _env_int("FACTOR_HISTORY_EFFECTIVE_MIN_DAYS", 20)
FACTOR_HISTORY_POSITIVE_RATIO_EFFECTIVE_MIN = _env_float("FACTOR_HISTORY_POSITIVE_RATIO_EFFECTIVE_MIN", 0.55)
FACTOR_HISTORY_POSITIVE_RATIO_REVERSE_MAX = _env_float("FACTOR_HISTORY_POSITIVE_RATIO_REVERSE_MAX", 0.45)
FACTOR_HISTORY_SPREAD_EFFECTIVE_MIN = _env_float("FACTOR_HISTORY_SPREAD_EFFECTIVE_MIN", 0.0)
FACTOR_HISTORY_SPREAD_REVERSE_MAX = _env_float("FACTOR_HISTORY_SPREAD_REVERSE_MAX", 0.0)

# Stock-data quality score and grade bands: current OK/WARN weights and A/B/C
# thresholds are readiness-display heuristics.
STOCK_DATA_QUALITY_OK_WEIGHT = _env_float("STOCK_DATA_QUALITY_OK_WEIGHT", 1.0)
STOCK_DATA_QUALITY_WARN_WEIGHT = _env_float("STOCK_DATA_QUALITY_WARN_WEIGHT", 0.55)
STOCK_DATA_QUALITY_SCORE_SCALE = _env_float("STOCK_DATA_QUALITY_SCORE_SCALE", 100.0)
STOCK_DATA_QUALITY_GRADE_A_CUTOFF = _env_float("STOCK_DATA_QUALITY_GRADE_A_CUTOFF", 85.0)
STOCK_DATA_QUALITY_GRADE_B_CUTOFF = _env_float("STOCK_DATA_QUALITY_GRADE_B_CUTOFF", 70.0)
STOCK_DATA_QUALITY_GRADE_C_CUTOFF = _env_float("STOCK_DATA_QUALITY_GRADE_C_CUTOFF", 50.0)

# Shadow-account rule inference defaults. The 70/30 boundary is a fixed K-26
# out-of-sample policy; inference values remain configurable and uncalibrated.
SHADOW_ACCOUNT_TRAIN_RATIO = 0.70
SHADOW_ACCOUNT_MIN_ROUNDTRIPS = _env_int("SHADOW_ACCOUNT_MIN_ROUNDTRIPS", 3)
SHADOW_ACCOUNT_UNKNOWN_CONFIDENCE = _env_float("SHADOW_ACCOUNT_UNKNOWN_CONFIDENCE", 0.2)
SHADOW_ACCOUNT_HOLD_SHORT_DAYS = _env_float("SHADOW_ACCOUNT_HOLD_SHORT_DAYS", 3.0)
SHADOW_ACCOUNT_HOLD_MEDIUM_DAYS = _env_float("SHADOW_ACCOUNT_HOLD_MEDIUM_DAYS", 10.0)
SHADOW_ACCOUNT_HOLD_LONG_DAYS = _env_float("SHADOW_ACCOUNT_HOLD_LONG_DAYS", 30.0)
SHADOW_ACCOUNT_CONFIDENCE_BASE = _env_float("SHADOW_ACCOUNT_CONFIDENCE_BASE", 0.45)
SHADOW_ACCOUNT_HOLD_CONFIDENCE_DIVISOR = _env_float("SHADOW_ACCOUNT_HOLD_CONFIDENCE_DIVISOR", 30.0)
SHADOW_ACCOUNT_HOLD_CONFIDENCE_CAP = _env_float("SHADOW_ACCOUNT_HOLD_CONFIDENCE_CAP", 0.90)
SHADOW_ACCOUNT_CHASING_HIGH_CUTOFF = _env_float("SHADOW_ACCOUNT_CHASING_HIGH_CUTOFF", 0.60)
SHADOW_ACCOUNT_CHASING_LOW_CUTOFF = _env_float("SHADOW_ACCOUNT_CHASING_LOW_CUTOFF", 0.20)
SHADOW_ACCOUNT_CHASING_CONFIDENCE_CENTER = _env_float("SHADOW_ACCOUNT_CHASING_CONFIDENCE_CENTER", 0.30)
SHADOW_ACCOUNT_CHASING_CONFIDENCE_CAP = _env_float("SHADOW_ACCOUNT_CHASING_CONFIDENCE_CAP", 0.85)
SHADOW_ACCOUNT_UNIVERSE_CONFIDENCE_BASE = _env_float("SHADOW_ACCOUNT_UNIVERSE_CONFIDENCE_BASE", 0.50)
SHADOW_ACCOUNT_UNIVERSE_CONFIDENCE_DIVISOR = _env_float("SHADOW_ACCOUNT_UNIVERSE_CONFIDENCE_DIVISOR", 20.0)
SHADOW_ACCOUNT_UNIVERSE_CONFIDENCE_CAP = _env_float("SHADOW_ACCOUNT_UNIVERSE_CONFIDENCE_CAP", 0.95)
SHADOW_ACCOUNT_UNIVERSE_MAX_SYMBOLS = _env_int("SHADOW_ACCOUNT_UNIVERSE_MAX_SYMBOLS", 200)
SHADOW_ACCOUNT_POSITION_MIN_BUYS = _env_int("SHADOW_ACCOUNT_POSITION_MIN_BUYS", 2)
SHADOW_ACCOUNT_POSITION_DEFAULT_CAPITAL = _env_float("SHADOW_ACCOUNT_POSITION_DEFAULT_CAPITAL", 1_000_000.0)
SHADOW_ACCOUNT_POSITION_CAPITAL_FLOOR = _env_float("SHADOW_ACCOUNT_POSITION_CAPITAL_FLOOR", 1000.0)
SHADOW_ACCOUNT_POSITION_SYMBOL_CAP = _env_int("SHADOW_ACCOUNT_POSITION_SYMBOL_CAP", 20)
SHADOW_ACCOUNT_POSITION_CONFIDENCE_DIVISOR = _env_float("SHADOW_ACCOUNT_POSITION_CONFIDENCE_DIVISOR", 40.0)
SHADOW_ACCOUNT_POSITION_CONFIDENCE_CAP = _env_float("SHADOW_ACCOUNT_POSITION_CONFIDENCE_CAP", 0.85)

# Trade-journal analyzer rule thresholds: A4 v1 pure-rule bias thresholds and
# review score buckets, externalized with no behavior change.
TRADE_JOURNAL_DISPOSITION_MEDIUM = _env_float("TRADE_JOURNAL_DISPOSITION_MEDIUM", 1.2)
TRADE_JOURNAL_DISPOSITION_HIGH = _env_float("TRADE_JOURNAL_DISPOSITION_HIGH", 1.5)
TRADE_JOURNAL_OVERTRADING_MIN_DAYS = _env_int("TRADE_JOURNAL_OVERTRADING_MIN_DAYS", 4)
TRADE_JOURNAL_OVERTRADING_BUSY_QUANTILE = _env_float("TRADE_JOURNAL_OVERTRADING_BUSY_QUANTILE", 0.75)
TRADE_JOURNAL_OVERTRADING_QUIET_QUANTILE = _env_float("TRADE_JOURNAL_OVERTRADING_QUIET_QUANTILE", 0.25)
TRADE_JOURNAL_OVERTRADING_MEDIUM = _env_float("TRADE_JOURNAL_OVERTRADING_MEDIUM", 0.3)
TRADE_JOURNAL_OVERTRADING_HIGH = _env_float("TRADE_JOURNAL_OVERTRADING_HIGH", 1.0)
TRADE_JOURNAL_CHASING_LOOKBACK_TRADES = _env_int("TRADE_JOURNAL_CHASING_LOOKBACK_TRADES", 3)
TRADE_JOURNAL_CHASING_RUNUP_MULTIPLIER = _env_float("TRADE_JOURNAL_CHASING_RUNUP_MULTIPLIER", 1.03)
TRADE_JOURNAL_CHASING_MEDIUM = _env_float("TRADE_JOURNAL_CHASING_MEDIUM", 0.4)
TRADE_JOURNAL_CHASING_HIGH = _env_float("TRADE_JOURNAL_CHASING_HIGH", 0.6)
TRADE_JOURNAL_ANCHORING_MIN_TRADES = _env_int("TRADE_JOURNAL_ANCHORING_MIN_TRADES", 5)
TRADE_JOURNAL_ANCHORING_CV_MAX = _env_float("TRADE_JOURNAL_ANCHORING_CV_MAX", 0.05)
TRADE_JOURNAL_ANCHORING_MEDIUM = _env_float("TRADE_JOURNAL_ANCHORING_MEDIUM", 0.33)
TRADE_JOURNAL_ANCHORING_HIGH = _env_float("TRADE_JOURNAL_ANCHORING_HIGH", 0.66)
TRADE_JOURNAL_REVIEW_SCORE_LOW = _env_int("TRADE_JOURNAL_REVIEW_SCORE_LOW", 70)
TRADE_JOURNAL_REVIEW_SCORE_MEDIUM = _env_int("TRADE_JOURNAL_REVIEW_SCORE_MEDIUM", 45)
TRADE_JOURNAL_REVIEW_SCORE_HIGH = _env_int("TRADE_JOURNAL_REVIEW_SCORE_HIGH", 20)
TRADE_JOURNAL_REVIEW_SCORE_MIN = _env_int("TRADE_JOURNAL_REVIEW_SCORE_MIN", 0)
TRADE_JOURNAL_REVIEW_SCORE_MAX = _env_int("TRADE_JOURNAL_REVIEW_SCORE_MAX", 100)

# Premarket workflow alert/tone thresholds: current values are report triage
# heuristics, externalized without changing the generated report shape.
PREMARKET_SENTIMENT_DOMINANCE_RATIO = _env_float("PREMARKET_SENTIMENT_DOMINANCE_RATIO", 1.5)
PREMARKET_HIGH_IMPACT_BEARISH_MIN = _env_int("PREMARKET_HIGH_IMPACT_BEARISH_MIN", 3)
PREMARKET_FLOATING_LOSS_WARN = _env_float("PREMARKET_FLOATING_LOSS_WARN", -0.10)
PREMARKET_FLOATING_LOSS_HIGH = _env_float("PREMARKET_FLOATING_LOSS_HIGH", -0.20)

# Event-driven workflow mapping bands: relation_strength to direct/secondary/
# weak impact labels. Source is mapping confidence heuristic, not LLM.
EVENT_WORKFLOW_DIRECT_MAPPING_CONFIDENCE = _env_float("EVENT_WORKFLOW_DIRECT_MAPPING_CONFIDENCE", 0.8)
EVENT_WORKFLOW_SECONDARY_MAPPING_CONFIDENCE = _env_float("EVENT_WORKFLOW_SECONDARY_MAPPING_CONFIDENCE", 0.6)
EVENT_WORKFLOW_CONFIDENCE_FALLBACK = _env_float("EVENT_WORKFLOW_CONFIDENCE_FALLBACK", 0.6)

# C-3 洞二·落库门:hint-only 命中(仅 RSS 赛道 hint、正文未命中)mapping_confidence 打折。
# 默认 0.6 数学上封顶 secondary(1.0×0.6=0.6 < direct 阈 0.8)——hint-only 恒 weak/secondary、诚实标弱。
EVENT_HINT_ONLY_MAPPING_DISCOUNT = _env_float("EVENT_HINT_ONLY_MAPPING_DISCOUNT", 0.6)
# C-3 洞二·扇出门:hint-only 影响仅当事件 severity 达标(财报/重大政策)才 EVENT_HIT;
# 白名单键 ⊆ event_extractor EVENT_TYPE_KEYWORDS 的 event_type。宽松起步、跑一轮看量再收。
EVENT_FANOUT_SEVERITY_WHITELIST = frozenset({"earnings", "policy"})
