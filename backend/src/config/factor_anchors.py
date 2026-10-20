"""Factor scoring anchors for :mod:`src.services.factor.factor_service`.

FACTOR-GOVERNANCE-001 externalizes the old heuristic values and calibrates the
linear best/worst anchors to the latest all-A-share distribution. Non-linear
scores remain heuristic and configurable.
"""
from __future__ import annotations

from dataclasses import dataclass

from src.config.domain_env import env_float


@dataclass(frozen=True)
class LinearAnchor:
    best: float
    worst: float


@dataclass(frozen=True)
class BandAnchor:
    low: float
    high: float
    ideal_low: float
    ideal_high: float


def _env_float(name: str, default: float) -> float:
    return env_float(name, default)


def _linear(name: str, *, best: float, worst: float) -> LinearAnchor:
    return LinearAnchor(
        best=_env_float(f"FACTOR_ANCHOR_{name}_BEST", best),
        worst=_env_float(f"FACTOR_ANCHOR_{name}_WORST", worst),
    )


def _band(name: str, *, low: float, high: float, ideal_low: float, ideal_high: float) -> BandAnchor:
    return BandAnchor(
        low=_env_float(f"FACTOR_ANCHOR_{name}_LOW", low),
        high=_env_float(f"FACTOR_ANCHOR_{name}_HIGH", high),
        ideal_low=_env_float(f"FACTOR_ANCHOR_{name}_IDEAL_LOW", ideal_low),
        ideal_high=_env_float(f"FACTOR_ANCHOR_{name}_IDEAL_HIGH", ideal_high),
    )


# Direction cutoffs: current defaults 69.41715984845602/39.17272183777941;
# source FACTOR-GOVERNANCE-001 Phase 2 revision, re-anchored on the
# annualized 2026-06-12 all-A-share panel to preserve legacy 65/35
# POSITIVE/NEGATIVE selection rates (9.38% / 3.59%).
DIRECTION_POSITIVE_CUTOFF = _env_float("FACTOR_DIRECTION_POSITIVE_CUTOFF", 69.41715984845602)
DIRECTION_NEGATIVE_CUTOFF = _env_float("FACTOR_DIRECTION_NEGATIVE_CUTOFF", 39.17272183777941)

# 因子 grade 分档阈值(0-100 分):>=A_MIN → A、>=B_MIN → B、>=C_MIN → C、else D;score=None → None(诚实缺档)。
FACTOR_GRADE_A_MIN = _env_float("FACTOR_GRADE_A_MIN", 75.0)
FACTOR_GRADE_B_MIN = _env_float("FACTOR_GRADE_B_MIN", 50.0)
FACTOR_GRADE_C_MIN = _env_float("FACTOR_GRADE_C_MIN", 25.0)

# Event catalyst scores: current values POSITIVE=70, NEGATIVE=30, NEUTRAL=50;
# source heuristic, pending event-study calibration beyond Phase 2.
EVENT_POSITIVE_SCORE = _env_float("FACTOR_EVENT_POSITIVE_SCORE", 70.0)
EVENT_NEGATIVE_SCORE = _env_float("FACTOR_EVENT_NEGATIVE_SCORE", 30.0)
EVENT_NEUTRAL_SCORE = _env_float("FACTOR_EVENT_NEUTRAL_SCORE", 50.0)
EVENT_DEFAULT_CONFIDENCE = _env_float("FACTOR_EVENT_DEFAULT_CONFIDENCE", 0.5)
# Event-loop blend: current values direct events 0.75 / loop evidence 0.25;
# source heuristic, externalized but not distribution-calibrated in Phase 2.
EVENT_DIRECT_WEIGHT = _env_float("FACTOR_EVENT_DIRECT_WEIGHT", 0.75)
EVENT_LOOP_WEIGHT = _env_float("FACTOR_EVENT_LOOP_WEIGHT", 0.25)

# Dividend adjustment scores: current values adjusted=65, unadjusted=45,
# external-confirmed adjusted=72; source heuristic / data-quality proxy.
DIVIDEND_ADJUSTED_SCORE = _env_float("FACTOR_DIVIDEND_ADJUSTED_SCORE", 65.0)
DIVIDEND_UNADJUSTED_SCORE = _env_float("FACTOR_DIVIDEND_UNADJUSTED_SCORE", 45.0)
DIVIDEND_EXTERNAL_ADJUSTED_SCORE = _env_float("FACTOR_DIVIDEND_EXTERNAL_ADJUSTED_SCORE", 72.0)

# Data-quality penalties: current base=100, missing penalty=12, stale penalty=8,
# stale after 90 days; source heuristic, pending governance of data freshness.
DATA_QUALITY_BASE_SCORE = _env_float("FACTOR_DATA_QUALITY_BASE_SCORE", 100.0)
DATA_QUALITY_MISSING_PENALTY = _env_float("FACTOR_DATA_QUALITY_MISSING_PENALTY", 12.0)
DATA_QUALITY_STALE_PENALTY = _env_float("FACTOR_DATA_QUALITY_STALE_PENALTY", 8.0)
DATA_QUALITY_STALE_DAYS = int(_env_float("FACTOR_DATA_QUALITY_STALE_DAYS", 90.0))

# Missing factor treatment: current neutral score=50; source
# DE-FABRICATION-001 DF-2 correctness fix. Missing factors stay in the
# composite denominator at a neutral score instead of being silently omitted,
# while per-factor confidence remains capped by _factor(...).
MISSING_FACTOR_NEUTRAL_SCORE = _env_float("FACTOR_MISSING_FACTOR_NEUTRAL_SCORE", 50.0)

# Valuation anchors: current defaults are 2026-06-12 p10/p90 (lower better);
# legacy heuristics were PE 8/80, PB 0.8/8, PS 0.5/10.
VALUATION_PE_TTM = _linear("VALUATION_PE_TTM", best=14.43157, worst=229.39115)
VALUATION_PB = _linear("VALUATION_PB", best=1.1168, worst=9.4511)
VALUATION_PS_TTM = _linear("VALUATION_PS_TTM", best=0.87434, worst=14.56774)

# Quality anchors: current defaults are 2026-06-12 p90/p10 (higher better).
# ROE and OCF/share are annualized from YTD financial_indicators before
# calibration and at runtime; ratio metrics are naturally cross-period stable.
# Legacy heuristics were ROE 25/0, gross margin 45/5, net margin 20/-5,
# OCF per share 3/-1, OCF/profit 150/-20, FCF margin 15/-10.
QUALITY_ROE = _linear("QUALITY_ROE", best=15.4816, worst=-8.38016)
QUALITY_GROSSPROFIT_MARGIN = _linear("QUALITY_GROSSPROFIT_MARGIN", best=54.89163, worst=8.02498)
QUALITY_NETPROFIT_MARGIN = _linear("QUALITY_NETPROFIT_MARGIN", best=22.3956, worst=-17.80162)
QUALITY_OCFPS = _linear("QUALITY_OCFPS", best=1.77232, worst=-2.0672)
QUALITY_OCF_TO_PROFIT = _linear("QUALITY_OCF_TO_PROFIT", best=664.707385, worst=-742.825731)
QUALITY_FREE_CASHFLOW_MARGIN = _linear("QUALITY_FREE_CASHFLOW_MARGIN", best=19.387047, worst=-89.842079)

# Growth anchors: current defaults are 2026-06-12 p90/p10 (higher better);
# legacy heuristics were revenue YoY 50/-20 and net-profit YoY 60/-30.
GROWTH_REVENUE_YOY = _linear("GROWTH_REVENUE_YOY", best=46.102155, worst=-25.937719)
GROWTH_NET_PROFIT_YOY = _linear("GROWTH_NET_PROFIT_YOY", best=127.143381, worst=-160.396173)

# Leverage anchors: current defaults are 2026-06-12 p10/p90 for debt/assets
# (lower better) and p90/p10 for liquidity ratios; legacy heuristics were
# debt/assets 20/85, current ratio 3/0.5, quick ratio 2/0.3.
LEVERAGE_DEBT_TO_ASSETS = _linear("LEVERAGE_DEBT_TO_ASSETS", best=13.82604, worst=73.3284)
LEVERAGE_CURRENT_RATIO = _linear("LEVERAGE_CURRENT_RATIO", best=5.70432, worst=0.84939)
LEVERAGE_QUICK_RATIO = _linear("LEVERAGE_QUICK_RATIO", best=4.8945, worst=0.56983)

# Momentum anchors: return bands remain legacy heuristic values; linear
# close/MA20, MA20/MA60, and drawdown anchors are 2026-06-12 p90/p10.
MOMENTUM_RET_20D = _band("MOMENTUM_RET_20D", low=-25.0, high=35.0, ideal_low=2.0, ideal_high=15.0)
MOMENTUM_RET_60D = _band("MOMENTUM_RET_60D", low=-35.0, high=60.0, ideal_low=5.0, ideal_high=30.0)
MOMENTUM_CLOSE_TO_MA20 = _linear("MOMENTUM_CLOSE_TO_MA20", best=2.946534, worst=-14.172269)
MOMENTUM_MA20_TO_MA60 = _linear("MOMENTUM_MA20_TO_MA60", best=12.314908, worst=-12.778217)
MOMENTUM_DRAWDOWN_60D = _linear("MOMENTUM_DRAWDOWN_60D", best=-8.781394, worst=-37.067949)

# Liquidity anchors: current turnover band 0/30 ideal 1..8 and volume-ratio band
# 0/5 ideal 0.8..2.2; source heuristic because these are non-linear bands.
LIQUIDITY_TURNOVER_RATE = _band("LIQUIDITY_TURNOVER_RATE", low=0.0, high=30.0, ideal_low=1.0, ideal_high=8.0)
LIQUIDITY_VOLUME_RATIO = _band("LIQUIDITY_VOLUME_RATIO", low=0.0, high=5.0, ideal_low=0.8, ideal_high=2.2)
