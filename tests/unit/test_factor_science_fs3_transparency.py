from __future__ import annotations

import pytest

from src.config import scoring_constants as scoring
from src.services.factor import factor_service
from src.services.factor.factor_science_transparency_service import factor_science_predictive_evidence_payload


pytestmark = pytest.mark.unit


def test_fs3_predictive_evidence_payload_is_honest_about_weak_evidence() -> None:
    payload = factor_science_predictive_evidence_payload()

    assert payload["evidence_status"] == "validated_economic_prior"
    assert payload["status_meaning"] == "validated_economic_prior_not_validated_prediction"
    assert payload["research_watchlist"] == []
    assert payload["source"]["audit_path"] == scoring.FACTOR_SCIENCE_ADMISSION_EVIDENCE_PATH

    valuation = payload["dimensions"]["valuation"]
    assert valuation["light_gate"]["pass"] is False
    assert valuation["claim"] == "insufficient_evidence_economic_prior"
    assert valuation["oos_rank_ic"] == pytest.approx(-0.0156286)
    assert valuation["metric_confidence"]["oos_rank_ic"]["score"] < 0.5

    liquidity = payload["dimensions"]["liquidity"]
    assert liquidity["light_gate"]["pass"] is True
    assert liquidity["claim"] == "diagnostic_emerging_signal_not_production_validated"
    assert payload["liquidity_emerging_signal"]["production_effect"] == "none"


def test_factor_snapshot_exposes_fs3_additive_fields_without_score_change(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        factor_service,
        "_load_stock_context",
        lambda ts_code: {
            "basic": {"name": "平安银行", "industry": "银行"},
            "daily_basic": {"pe_ttm": 8.0, "pb": 0.8, "ps_ttm": 2.0, "turnover_rate": 1.2, "volume_ratio": 1.0},
            "quotes": [
                {"trade_date": f"2025-01-{(idx % 28) + 1:02d}", "close_adj": 10.0 + idx * 0.1}
                for idx in range(70)
            ],
            "price_adjustment": {"adjusted": True, "mode": "qfq", "rows": []},
            "financial": {},
            "incomes": [],
            "balances": [],
            "cashflows": [],
            "recent_impacts": [],
        },
    )
    monkeypatch.setattr(
        factor_service,
        "compute_market_regime",
        lambda: {"dynamic_weights": None, "latest_trade_date": "2025-01-28", "market_phase": "neutral"},
    )
    monkeypatch.setattr(
        factor_service,
        "tradable_snapshot",
        lambda ts_code, as_of_date=None: {"ts_code": ts_code, "is_tradable": True, "can_enter": True, "can_exit": True},
    )

    snapshot = factor_service.compute_factor_snapshot("000001.SZ", persist=False)

    assert snapshot["factor_predictive_evidence"]["evidence_status"] == "validated_economic_prior"
    assert snapshot["factor_predictive_evidence"]["dimensions"]["quality"]["light_gate"]["pass"] is False
    assert snapshot["factor_predictive_evidence"]["dimensions"]["quality"]["claim"] == "insufficient_evidence_economic_prior"
    assert snapshot["factor_predictive_evidence"]["dimensions"]["liquidity"]["light_gate"]["pass"] is True

    factors_by_key = {factor["key"]: factor for factor in snapshot["factors"]}
    assert factors_by_key["valuation"]["predictive_evidence"]["source"]["audit_path"] == scoring.FACTOR_SCIENCE_ADMISSION_EVIDENCE_PATH
    assert factors_by_key["valuation"]["predictive_evidence"]["claim"] == "insufficient_evidence_economic_prior"
    assert factors_by_key["liquidity"]["predictive_evidence"]["claim"] == "diagnostic_emerging_signal_not_production_validated"

    recomputed = factor_service._composite_from_factors(snapshot["factors"], snapshot["weights"])
    assert snapshot["composite_score"] == pytest.approx(round(recomputed["score"], 2), abs=1e-12)
    assert set(snapshot) >= {
        "composite_score",
        "composite_direction",
        "composite_coverage",
        "weights",
        "base_weights",
        "factors",
        "summary",
    }
