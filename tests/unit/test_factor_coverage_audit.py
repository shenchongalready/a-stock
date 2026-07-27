from __future__ import annotations

from datetime import date, timedelta

import pytest

from src.quant.risk_model.coverage import factor_exposure_coverage_report
from src.quant.risk_model.coverage_impact import factor_covariance_degradation_cross_reference


pytestmark = pytest.mark.unit


def test_fc1_factor_coverage_golden_available_start_and_pit() -> None:
    dates = [date(2026, 1, 1) + timedelta(days=idx) for idx in range(5)]
    rows = []
    for idx, trade_date in enumerate(dates):
        for code in ("000001.SZ", "000002.SZ", "000003.SZ", "000004.SZ"):
            rows.append({"trade_date": trade_date, "ts_code": code, "factor": "size", "value": 1.0})
        growth_codes = ("000001.SZ", "000002.SZ") if idx == 0 else ("000001.SZ", "000002.SZ", "000003.SZ")
        for code in growth_codes:
            rows.append({"trade_date": trade_date, "ts_code": code, "factor": "style:growth", "value": 0.5})
    rows.append({"trade_date": date(2026, 1, 10), "ts_code": "999999.SZ", "factor": "size", "value": 9.0})

    result = factor_exposure_coverage_report(
        rows,
        as_of=dates[-1],
        style_factors=("size", "growth", "leverage"),
        stable_threshold=0.75,
        stable_days=2,
    )

    assert result["status"] == "ok"
    assert result["as_of"] == "2026-01-05"
    assert result["date_count"] == 5
    assert result["pit"] == "uses persisted factor_exposures with trade_date <= as_of"
    assert result["config"]["universe_definition"] == "daily union of ts_code with any selected style exposure row"
    size = result["factors"]["size"]
    assert size["available_start_date"] == "2026-01-01"
    assert size["daily"][0] == {
        "trade_date": "2026-01-01",
        "universe_count": 4,
        "covered_count": 4,
        "coverage_ratio": 1.0,
        "status": "ok",
    }
    growth = result["factors"]["growth"]
    assert growth["daily"][0]["coverage_ratio"] == pytest.approx(0.5)
    assert growth["daily"][1]["coverage_ratio"] == pytest.approx(0.75)
    assert growth["available_start_date"] == "2026-01-02"
    assert growth["monthly"][-1]["month"] == "2026-01"
    assert growth["monthly"][-1]["trade_date"] == "2026-01-05"
    assert result["factors"]["leverage"]["status"] == "insufficient"
    assert result["factors"]["leverage"]["diagnostics"]["reason"] == "coverage_never_stably_crossed_threshold"


def test_fc1_factor_coverage_marks_empty_input_insufficient() -> None:
    result = factor_exposure_coverage_report(
        [],
        as_of=date(2026, 1, 1),
        style_factors=("growth",),
        stable_threshold=0.9,
        stable_days=2,
    )

    assert result["status"] == "insufficient_data"
    assert result["date_count"] == 0
    assert result["factors"]["growth"]["status"] == "insufficient"
    assert result["factors"]["growth"]["daily"] == []


def test_fc1_factor_coverage_rejects_invalid_config() -> None:
    with pytest.raises(ValueError, match="stable_threshold"):
        factor_exposure_coverage_report([], stable_threshold=1.1)
    with pytest.raises(ValueError, match="stable_days"):
        factor_exposure_coverage_report([], stable_days=0)


def test_fc2_cross_references_late_start_covariance_degradation() -> None:
    dates = [date(2026, 1, 1) + timedelta(days=idx) for idx in range(6)]
    rows = []
    for idx, trade_date in enumerate(dates):
        for code in ("000001.SZ", "000002.SZ", "000003.SZ", "000004.SZ"):
            rows.append({"trade_date": trade_date, "ts_code": code, "factor": "size", "value": 1.0})
            if idx >= 2:
                rows.append({"trade_date": trade_date, "ts_code": code, "factor": "style:leverage", "value": 0.2})
            if idx >= 4:
                rows.append({"trade_date": trade_date, "ts_code": code, "factor": "style:growth", "value": 0.3})
    coverage = factor_exposure_coverage_report(
        rows,
        style_factors=("size", "leverage", "growth"),
        stable_threshold=0.95,
        stable_days=2,
    )

    result = factor_covariance_degradation_cross_reference(
        coverage,
        [
            {
                "trade_date": dates[2],
                "reason": "not enough factor return history for covariance",
                "covariance_written": 0,
                "factor_history_counts": {"style:leverage": 1},
            },
            {
                "trade_date": dates[4],
                "reason": "not enough factor return history for covariance",
                "covariance_written": 0,
                "factor_history_counts": {"style:growth": 1, "style:leverage": 3},
            },
            {
                "trade_date": dates[5],
                "reason": "degenerate factor covariance forecast",
                "covariance_written": 0,
                "factor_history_counts": {"style:size": 6},
            },
        ],
        required_complete_observations=2,
    )

    assert result["config"]["required_complete_observations"] == 2
    assert result["factor_covariance_available_start"]["size"]["covariance_available_start_date"] == "2026-01-02"
    assert result["factor_covariance_available_start"]["leverage"]["covariance_available_start_date"] == "2026-01-04"
    assert result["factor_covariance_available_start"]["growth"]["covariance_available_start_date"] == "2026-01-06"
    assert result["degradation_cross_reference"][0]["classification"] == "benign_late_start_degradation"
    assert result["degradation_cross_reference"][0]["triggering_factors"] == ["leverage"]
    assert result["degradation_cross_reference"][0]["trigger_details"][0]["coverage_ratio_on_day"] == pytest.approx(1.0)
    assert result["degradation_cross_reference"][1]["triggering_factors"] == ["growth"]
    assert result["degradation_cross_reference"][2]["classification"] == "other_degradation"
    assert result["degradation_cross_reference"][2]["triggering_factors"] == []
    assert result["summary"] == {"benign_late_start_degradation": 2, "other_degradation": 1}
