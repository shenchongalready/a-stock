import pytest

from src.config import scoring_constants as scoring
from src.services.factor import factor_service


pytestmark = pytest.mark.unit


EXPECTED_BASE_WEIGHTS = {
    "valuation": 0.16,
    "quality": 0.16,
    "growth": 0.14,
    "leverage": 0.10,
    "momentum": 0.16,
    "liquidity": 0.08,
    "event": 0.10,
    "dividend_adjustment": 0.05,
    "data_quality": 0.05,
}


def test_fs2_preserves_market_regime_base_weights_and_marks_validated_prior() -> None:
    assert scoring.MARKET_REGIME_BASE_FACTOR_WEIGHTS == EXPECTED_BASE_WEIGHTS
    assert scoring.MARKET_REGIME_BASE_FACTOR_WEIGHT_EVIDENCE_STATUS == "validated_economic_prior"
    assert set(scoring.MARKET_REGIME_BASE_FACTOR_WEIGHT_EVIDENCE) == set(EXPECTED_BASE_WEIGHTS)

    for factor_key, metadata in scoring.MARKET_REGIME_BASE_FACTOR_WEIGHT_EVIDENCE.items():
        assert metadata == {
            "evidence_status": "validated_economic_prior",
            "evidence_source": (
                "resources/governance/"
                "factor-science-001-increment-1a-dedup-admission-20260622100218.json"
            ),
            "fs2_decision": "preserve_economic_prior_weight",
            "diagnostic_note": "liquidity showed a light-gate diagnostic signal only; no production tilt applied",
        }
        assert factor_key in scoring.MARKET_REGIME_BASE_FACTOR_WEIGHTS


def test_increment_1a_research_alpha_watchlist_is_empty_after_dedup() -> None:
    assert scoring.FACTOR_SCIENCE_RESEARCH_ALPHA_WATCHLIST == ()


def test_fs2_composite_score_is_unchanged_by_governance_metadata() -> None:
    factors = [
        {"key": "valuation", "score": 70.0},
        {"key": "quality", "score": 80.0},
        {"key": "growth", "score": 60.0},
        {"key": "leverage", "score": 50.0},
        {"key": "momentum", "score": 65.0},
        {"key": "liquidity", "score": 55.0},
        {"key": "event", "score": None},
        {"key": "dividend_adjustment", "score": 75.0},
        {"key": "data_quality", "score": 90.0},
    ]

    stats = factor_service._composite_from_factors(factors, scoring.MARKET_REGIME_BASE_FACTOR_WEIGHTS)
    expected_score = (
        70.0 * 0.16
        + 80.0 * 0.16
        + 60.0 * 0.14
        + 50.0 * 0.10
        + 65.0 * 0.16
        + 55.0 * 0.08
        + factor_service.anchors.MISSING_FACTOR_NEUTRAL_SCORE * 0.10
        + 75.0 * 0.05
        + 90.0 * 0.05
    )

    assert stats["score"] == pytest.approx(expected_score, abs=1e-12)
    assert stats["coverage"] == pytest.approx(0.90, abs=1e-12)
    assert stats["total_weight"] == pytest.approx(1.0, abs=1e-12)
