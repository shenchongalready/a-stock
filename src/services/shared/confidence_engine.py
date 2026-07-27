from __future__ import annotations

from typing import Any

from src.config import scoring_constants as scoring

SOURCE_PROFILES: dict[str, dict[str, Any]] = scoring.CONFIDENCE_SOURCE_PROFILES


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def source_profile(source: str | None) -> dict[str, Any]:
    return SOURCE_PROFILES.get((source or "").strip(), scoring.CONFIDENCE_UNKNOWN_SOURCE_PROFILE)


def source_confidence(source: str | None) -> float:
    return float(source_profile(source)["confidence"])


def source_priority(source: str | None) -> int:
    return int(source_profile(source)["priority"])


def source_type(source: str | None) -> str:
    return str(source_profile(source)["source_type"])


def source_tier(source: str | None) -> str:
    return str(source_profile(source)["tier"])


def source_tier_label(source: str | None) -> str:
    return str(source_profile(source)["label"])


def mapping_confidence_for_source(source: str | None, *, direct: bool) -> float:
    if not direct:
        return scoring.CONFIDENCE_MAPPING_INDIRECT_DEFAULT
    priority = source_priority(source)
    if priority >= scoring.CONFIDENCE_MAPPING_PRIORITY_ANNOUNCEMENT:
        return scoring.CONFIDENCE_MAPPING_SCORE_ANNOUNCEMENT
    if priority >= scoring.CONFIDENCE_MAPPING_PRIORITY_STOCK_NEWS:
        return scoring.CONFIDENCE_MAPPING_SCORE_STOCK_NEWS
    if priority >= scoring.CONFIDENCE_MAPPING_PRIORITY_MARKET_SIGNAL:
        return scoring.CONFIDENCE_MAPPING_SCORE_MARKET_SIGNAL
    if priority >= scoring.CONFIDENCE_MAPPING_PRIORITY_GLOBAL_NEWS:
        return scoring.CONFIDENCE_MAPPING_SCORE_GLOBAL_NEWS
    return scoring.CONFIDENCE_MAPPING_SCORE_FALLBACK


def compute_event_confidence(
    *,
    source_confidence: float | None,
    extraction_confidence: float | None,
    mapping_confidence: float | None = None,
    market_validation_score: float | None = None,
) -> dict[str, Any]:
    """Weighted confidence used by the event-driven news pipeline.

    The document explicitly asks for weighted averaging instead of multiplying
    sub-scores. Unknown market validation defaults to a neutral 0.50.
    """
    scores = {
        "source": clamp(source_confidence if source_confidence is not None else scoring.CONFIDENCE_SCORE_DEFAULT),
        "extraction": clamp(extraction_confidence if extraction_confidence is not None else scoring.CONFIDENCE_SCORE_DEFAULT),
        "mapping": clamp(mapping_confidence if mapping_confidence is not None else scoring.CONFIDENCE_SCORE_DEFAULT),
        "freshness": scoring.CONFIDENCE_FRESHNESS_DEFAULT,
        "consistency": scoring.CONFIDENCE_CONSISTENCY_DEFAULT,
        "market_validation": clamp(
            market_validation_score if market_validation_score is not None else scoring.CONFIDENCE_MARKET_VALIDATION_NEUTRAL
        ),
    }
    weights = scoring.CONFIDENCE_WEIGHTS
    final = sum(scores[k] * weights[k] for k in weights)
    return {
        "final_confidence": round(clamp(final), 3),
        "breakdown": {k: round(v, 3) for k, v in scores.items()},
        "weights": weights,
    }
