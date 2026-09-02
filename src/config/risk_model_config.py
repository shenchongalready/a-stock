"""Risk-model configuration for CNE5-style exposure construction.

Defaults follow Barra CNE5 public methodology descriptions where available:
Beta 252 trading days with 63d half-life; Momentum 504d history lagged 21d
with 126d half-life; Residual Volatility DASTD 252d/42d half-life; Liquidity
STOM/STOQ/STOA over 21/63/252 trading days. Overrides are guarded by
``domain_env`` (windows/half-lives must be positive).
"""
from __future__ import annotations

from src.config.domain_env import env_choice, env_csv, env_float, env_int


RISK_MODEL_CNE5_STYLE_FACTORS = (
    "size",
    "beta",
    "momentum",
    "residual_volatility",
    "nonlinear_size",
    "book_to_price",
    "liquidity",
    "earnings_yield",
    "growth",
    "leverage",
)


# Barra CNE5 Beta descriptor: 252 trading-day regression, 63d half-life.
RISK_MODEL_CNE5_BETA_WINDOW_DAYS = env_int("RISK_MODEL_CNE5_BETA_WINDOW_DAYS", 252)
RISK_MODEL_CNE5_BETA_HALFLIFE_DAYS = env_int("RISK_MODEL_CNE5_BETA_HALFLIFE_DAYS", 63)

# Barra CNE5 RSTR/Momentum descriptor: 504d excess-return window, lagged 21d,
# 126d half-life so the most recent month is excluded.
RISK_MODEL_CNE5_MOMENTUM_WINDOW_DAYS = env_int("RISK_MODEL_CNE5_MOMENTUM_WINDOW_DAYS", 504)
RISK_MODEL_CNE5_MOMENTUM_LAG_DAYS = env_int("RISK_MODEL_CNE5_MOMENTUM_LAG_DAYS", 21)
RISK_MODEL_CNE5_MOMENTUM_HALFLIFE_DAYS = env_int("RISK_MODEL_CNE5_MOMENTUM_HALFLIFE_DAYS", 126)

# Barra CNE5 Residual Volatility: DASTD uses 252d excess returns with 42d
# half-life; CMRA uses 12 monthly cumulative-return observations.
RISK_MODEL_CNE5_RESIDVOL_WINDOW_DAYS = env_int("RISK_MODEL_CNE5_RESIDVOL_WINDOW_DAYS", 252)
RISK_MODEL_CNE5_RESIDVOL_HALFLIFE_DAYS = env_int("RISK_MODEL_CNE5_RESIDVOL_HALFLIFE_DAYS", 42)
RISK_MODEL_CNE5_CMRA_MONTHS = env_int("RISK_MODEL_CNE5_CMRA_MONTHS", 12)

# Barra CNE5 Liquidity descriptors: STOM/STOQ/STOA approximate 1/3/12 month
# turnover sums using 21/63/252 trading-day windows.
RISK_MODEL_CNE5_LIQUIDITY_STOM_DAYS = env_int("RISK_MODEL_CNE5_LIQUIDITY_STOM_DAYS", 21)
RISK_MODEL_CNE5_LIQUIDITY_STOQ_DAYS = env_int("RISK_MODEL_CNE5_LIQUIDITY_STOQ_DAYS", 63)
RISK_MODEL_CNE5_LIQUIDITY_STOA_DAYS = env_int("RISK_MODEL_CNE5_LIQUIDITY_STOA_DAYS", 252)

# Cross-sectional winsorization for descriptors and final style exposures.
RISK_MODEL_CNE5_WINSOR_MAD_MULTIPLIER = env_float("RISK_MODEL_CNE5_WINSOR_MAD_MULTIPLIER", 3.0)

# Barra CNE5 risk forecast defaults: factor variance uses short 84d half-life,
# factor correlation uses long 252d half-life, with configurable Newey-West
# autocorrelation lags for factor-return covariance adjustment.
RISK_MODEL_CNE5_FACTOR_VARIANCE_HALFLIFE_DAYS = env_int("RISK_MODEL_CNE5_FACTOR_VARIANCE_HALFLIFE_DAYS", 84)
RISK_MODEL_CNE5_FACTOR_CORRELATION_HALFLIFE_DAYS = env_int("RISK_MODEL_CNE5_FACTOR_CORRELATION_HALFLIFE_DAYS", 252)
RISK_MODEL_CNE5_NEWEY_WEST_LAGS = env_int("RISK_MODEL_CNE5_NEWEY_WEST_LAGS", 5)

# Barra-style specific risk uses EWMA idiosyncratic volatility and Bayesian
# shrinkage toward a same-industry structural mean.  The shrinkage weight is a
# governed starting value pending RM-6 bias calibration; it must stay in [0, 1].
RISK_MODEL_CNE5_SPECIFIC_RISK_HALFLIFE_DAYS = env_int("RISK_MODEL_CNE5_SPECIFIC_RISK_HALFLIFE_DAYS", 84)
RISK_MODEL_CNE5_SPECIFIC_RISK_MIN_OBSERVATIONS = env_int("RISK_MODEL_CNE5_SPECIFIC_RISK_MIN_OBSERVATIONS", 20)
RISK_MODEL_CNE5_SPECIFIC_RISK_SHRINKAGE_WEIGHT = env_float("RISK_MODEL_CNE5_SPECIFIC_RISK_SHRINKAGE_WEIGHT", 0.35)
if not 0 <= RISK_MODEL_CNE5_SPECIFIC_RISK_SHRINKAGE_WEIGHT <= 1:
    raise ValueError("RISK_MODEL_CNE5_SPECIFIC_RISK_SHRINKAGE_WEIGHT must be between 0 and 1")

# Daily risk-model worker resource envelope.  The production backfill worker is
# capped at 3 GiB; the default soft stop therefore fires at 80% (2.4 GiB) and
# leaves room for the worker parent, DB driver buffers and allocator lag.  The
# 512 MiB floor covers the non-splittable cross-sectional regression/covariance
# stage plus the Python worker baseline.  It is evidence for capacity planning,
# not permission to increase the container hard limit.
RISK_MODEL_DAILY_MEMORY_HARD_LIMIT_MB = env_int("RISK_MODEL_DAILY_MEMORY_HARD_LIMIT_MB", 3072)
RISK_MODEL_DAILY_MEMORY_SOFT_LIMIT_RATIO = env_float("RISK_MODEL_DAILY_MEMORY_SOFT_LIMIT_RATIO", 0.80)
RISK_MODEL_DAILY_MEMORY_FLOOR_MB = env_int("RISK_MODEL_DAILY_MEMORY_FLOOR_MB", 512)
RISK_MODEL_DAILY_EXPOSURE_CHUNK_SIZE = env_int("RISK_MODEL_DAILY_EXPOSURE_CHUNK_SIZE", 250)
RISK_MODEL_DAILY_SPECIFIC_RISK_CHUNK_SIZE = env_int("RISK_MODEL_DAILY_SPECIFIC_RISK_CHUNK_SIZE", 500)
RISK_MODEL_DAILY_ORPHAN_STALE_MINUTES = env_int("RISK_MODEL_DAILY_ORPHAN_STALE_MINUTES", 30)
if not 0 < RISK_MODEL_DAILY_MEMORY_SOFT_LIMIT_RATIO < 1:
    raise ValueError("RISK_MODEL_DAILY_MEMORY_SOFT_LIMIT_RATIO must be between 0 and 1")
if RISK_MODEL_DAILY_MEMORY_FLOOR_MB >= RISK_MODEL_DAILY_MEMORY_HARD_LIMIT_MB:
    raise ValueError("RISK_MODEL_DAILY_MEMORY_FLOOR_MB must be below the hard limit")

# RM-002-C VRA diagnostic default. Barra-style volatility regime adjustment
# commonly uses a short 42d half-life; VRA-1 only measures shadow lambda and
# never mutates the base EWMA/Newey-West/PSD covariance estimate.
RISK_MODEL_VRA_MODE = env_choice("RISK_MODEL_VRA_MODE", "block", allowed=("off", "global", "block"))
RISK_MODEL_VRA_HALFLIFE_DAYS = env_int("RISK_MODEL_VRA_HALFLIFE_DAYS", 42)
RISK_MODEL_VRA_TRAILING_WINDOW_DAYS = env_int("RISK_MODEL_VRA_TRAILING_WINDOW_DAYS", 252)
RISK_MODEL_VRA_BLOCKS = env_csv("RISK_MODEL_VRA_BLOCKS", ("industry",), allowed=("country", "style", "industry"))

# RM-002 A factor-direction monitoring windows.  Defaults use trading-day
# approximations for 1y/3y and a full-history window; outputs are descriptive
# diagnostics only and must not mutate risk-model factor-return history.
RISK_MODEL_DIRECTION_WINDOW_1Y_DAYS = env_int("RISK_MODEL_DIRECTION_WINDOW_1Y_DAYS", 252)
RISK_MODEL_DIRECTION_WINDOW_3Y_DAYS = env_int("RISK_MODEL_DIRECTION_WINDOW_3Y_DAYS", 756)
RISK_MODEL_DIRECTION_MIN_OBSERVATIONS = env_int("RISK_MODEL_DIRECTION_MIN_OBSERVATIONS", 20)
RISK_MODEL_DIRECTION_TOP_N_DAYS = env_int("RISK_MODEL_DIRECTION_TOP_N_DAYS", 5)
RISK_MODEL_DIRECTION_TRADING_DAYS_PER_YEAR = env_int("RISK_MODEL_DIRECTION_TRADING_DAYS_PER_YEAR", 252)

# RM-002 E / FD-3 orthogonality health threshold.  CNE5 orthogonalization is
# estimated with market-cap weights, so validation must use cap-weighted
# exposure correlation; equal-weighted correlation is diagnostic only.
RISK_MODEL_ORTHOGONALITY_CORRELATION_ABS_THRESHOLD = env_float(
    "RISK_MODEL_ORTHOGONALITY_CORRELATION_ABS_THRESHOLD",
    0.10,
)
if not 0 <= RISK_MODEL_ORTHOGONALITY_CORRELATION_ABS_THRESHOLD <= 1:
    raise ValueError("RISK_MODEL_ORTHOGONALITY_CORRELATION_ABS_THRESHOLD must be between 0 and 1")

# RM-002 D / FC-1 exposure coverage audit.  A factor is considered available
# only after coverage stays above the governed threshold for a consecutive
# window; missing history remains insufficient rather than being backfilled.
RISK_MODEL_COVERAGE_STABLE_THRESHOLD = env_float("RISK_MODEL_COVERAGE_STABLE_THRESHOLD", 0.95)
RISK_MODEL_COVERAGE_STABLE_DAYS = env_int("RISK_MODEL_COVERAGE_STABLE_DAYS", 20)
if not 0 <= RISK_MODEL_COVERAGE_STABLE_THRESHOLD <= 1:
    raise ValueError("RISK_MODEL_COVERAGE_STABLE_THRESHOLD must be between 0 and 1")
if RISK_MODEL_COVERAGE_STABLE_DAYS <= 0:
    raise ValueError("RISK_MODEL_COVERAGE_STABLE_DAYS must be > 0")

# NEUTRALIZE-001 factor-set governance.  Risk-style exposures are controls to
# remove from production stock-picking signals; reward-style exposures can be
# intentionally retained by the ``risk`` preset.  The env overrides are guarded
# against unknown CNE5 style names, and every CNE5 style must be classified.
RISK_MODEL_NEUTRALIZATION_RISK_STYLE_FACTORS = env_csv(
    "RISK_MODEL_NEUTRALIZATION_RISK_STYLE_FACTORS",
    ("size", "nonlinear_size", "beta", "residual_volatility", "liquidity", "leverage", "momentum"),
    allowed=RISK_MODEL_CNE5_STYLE_FACTORS,
)
RISK_MODEL_NEUTRALIZATION_REWARD_STYLE_FACTORS = env_csv(
    "RISK_MODEL_NEUTRALIZATION_REWARD_STYLE_FACTORS",
    ("book_to_price", "earnings_yield", "growth"),
    allowed=RISK_MODEL_CNE5_STYLE_FACTORS,
)
RISK_MODEL_NEUTRALIZATION_FULL_STYLE_FACTORS = env_csv(
    "RISK_MODEL_NEUTRALIZATION_FULL_STYLE_FACTORS",
    RISK_MODEL_CNE5_STYLE_FACTORS,
    allowed=RISK_MODEL_CNE5_STYLE_FACTORS,
)
_classified_styles = set(RISK_MODEL_NEUTRALIZATION_RISK_STYLE_FACTORS) | set(RISK_MODEL_NEUTRALIZATION_REWARD_STYLE_FACTORS)
_overlap_styles = set(RISK_MODEL_NEUTRALIZATION_RISK_STYLE_FACTORS) & set(RISK_MODEL_NEUTRALIZATION_REWARD_STYLE_FACTORS)
if set(RISK_MODEL_NEUTRALIZATION_FULL_STYLE_FACTORS) != set(RISK_MODEL_CNE5_STYLE_FACTORS):
    raise ValueError("RISK_MODEL_NEUTRALIZATION_FULL_STYLE_FACTORS must include all CNE5 style factors")
if _classified_styles != set(RISK_MODEL_CNE5_STYLE_FACTORS):
    missing = sorted(set(RISK_MODEL_CNE5_STYLE_FACTORS) - _classified_styles)
    extra = sorted(_classified_styles - set(RISK_MODEL_CNE5_STYLE_FACTORS))
    raise ValueError(
        "RISK_MODEL_NEUTRALIZATION risk/reward style factors must cover all CNE5 styles"
        f" exactly; missing={missing}, extra={extra}"
    )
if _overlap_styles:
    raise ValueError(f"RISK_MODEL_NEUTRALIZATION risk/reward style factors overlap: {sorted(_overlap_styles)}")
