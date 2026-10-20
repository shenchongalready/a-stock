"""Governed switches for academic fundamental score period handling."""

from __future__ import annotations

from src.config.domain_env import env_choice, env_float


FUND_SCORE_PERIOD_BASIS = env_choice("FUND_SCORE_PERIOD_BASIS", "ttm", allowed=("same_type_yoy", "ttm"))

# Beneish inputs are accounting ratios. Empirical implementations commonly
# winsorize extreme statement ratios before applying the published coefficients;
# these wide fixed guards only block near-zero denominator artifacts and are not
# fitted to A-share flag rates.
FUND_SCORE_BENEISH_EPSILON = env_float("FUND_SCORE_BENEISH_EPSILON", 1e-9)
FUND_SCORE_BENEISH_INDEX_MIN = env_float("FUND_SCORE_BENEISH_INDEX_MIN", 0.0)
FUND_SCORE_BENEISH_INDEX_MAX = env_float("FUND_SCORE_BENEISH_INDEX_MAX", 10.0)
FUND_SCORE_BENEISH_TATA_MIN = env_float("FUND_SCORE_BENEISH_TATA_MIN", -2.0)
FUND_SCORE_BENEISH_TATA_MAX = env_float("FUND_SCORE_BENEISH_TATA_MAX", 2.0)
