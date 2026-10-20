"""Read-only FACTOR-SCIENCE transparency payloads.

The payloads are static governance evidence copied from reviewed audits. This
module must not read audit files or run factor evaluation on request paths.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from src.config import scoring_constants as scoring


_NUMERIC_METRICS = ("oos_rank_ic", "icir", "coverage")


def factor_science_predictive_evidence_payload() -> dict[str, Any]:
    dimensions = {
        key: _dimension_payload(key, value)
        for key, value in scoring.FACTOR_SCIENCE_COMPOSITE_DIMENSION_EVIDENCE.items()
    }
    return {
        "evidence_status": scoring.MARKET_REGIME_BASE_FACTOR_WEIGHT_EVIDENCE_STATUS,
        "status_meaning": "validated_economic_prior_not_validated_prediction",
        "interpretation": (
            "5.5 年去重 + BH-FDR + 经济维度公平门后,暂无足够证据推翻经济先验;"
            "生产权重保留经济先验,不声明为已验证预测力。"
        ),
        "source": deepcopy(scoring.FACTOR_SCIENCE_PREDICTIVE_EVIDENCE_SOURCE),
        "liquidity_emerging_signal": deepcopy(scoring.FACTOR_SCIENCE_LIQUIDITY_EMERGING_SIGNAL),
        "research_watchlist": [deepcopy(item) for item in scoring.FACTOR_SCIENCE_RESEARCH_ALPHA_WATCHLIST],
        "dimensions": dimensions,
    }


def factor_science_predictive_evidence_for_factor(factor_key: str) -> dict[str, Any] | None:
    raw = scoring.FACTOR_SCIENCE_COMPOSITE_DIMENSION_EVIDENCE.get(factor_key)
    if raw is None:
        return None
    return _dimension_payload(factor_key, raw)


def _dimension_payload(factor_key: str, raw: dict[str, Any]) -> dict[str, Any]:
    confidence = _metric_confidence(raw)
    light_gate = deepcopy(raw.get("light_gate") or {})
    light_pass = light_gate.get("status") == "pass"
    return {
        "factor_key": factor_key,
        "oos_rank_ic": raw.get("oos_rank_ic"),
        "icir": raw.get("icir"),
        "coverage": raw.get("coverage"),
        "light_gate": {"pass": light_pass, **light_gate},
        "metric_confidence": {metric: confidence for metric in _NUMERIC_METRICS},
        "source": deepcopy(scoring.FACTOR_SCIENCE_PREDICTIVE_EVIDENCE_SOURCE),
        "evidence_status": scoring.MARKET_REGIME_BASE_FACTOR_WEIGHT_EVIDENCE_STATUS,
        "claim": (
            "diagnostic_emerging_signal_not_production_validated"
            if light_pass
            else "insufficient_evidence_economic_prior"
        ),
    }


def _metric_confidence(raw: dict[str, Any]) -> dict[str, Any]:
    windows = int(raw.get("oos_measured_windows") or 0)
    light_gate = raw.get("light_gate") or {}
    if windows <= 0:
        score = 0.2
        basis = "no measured OOS windows for this dimension; metric unavailable except coverage"
    elif light_gate.get("status") == "pass":
        score = 0.62
        basis = "measured OOS evidence passed light gate but remains diagnostic only"
    else:
        score = 0.45
        basis = "measured OOS evidence failed one or more light-gate checks"
    return {"score": score, "basis": basis, "oos_measured_windows": windows}
