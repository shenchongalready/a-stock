from __future__ import annotations

from datetime import date

import pytest

from src.quant.factor_science_prep import (
    estimate_runtime_seconds,
    factor_batches,
    monthly_non_overlapping_dates,
    non_overlapping_t_stat,
    top_quintile_turnover,
)
from src.services.factor import factor_science_prep_service as prep_service
from src.services.factor import factor_service


pytestmark = pytest.mark.unit


def test_monthly_non_overlapping_dates_require_forward_horizon() -> None:
    days = [date(2024, 1, 2), date(2024, 1, 3), date(2024, 2, 1), date(2024, 2, 2)]

    selected = monthly_non_overlapping_dates(days, start=date(2024, 1, 1), end=date(2024, 2, 28), horizon=1)

    assert selected == [date(2024, 1, 2), date(2024, 2, 1)]


def test_factor_batches_keep_order_and_size() -> None:
    assert factor_batches(["a", "b", "c", "d", "e"], batch_size=2) == [["a", "b"], ["c", "d"], ["e"]]


def test_non_overlapping_t_stat_matches_manual() -> None:
    values = [0.01, 0.03, -0.01, 0.02]

    result = non_overlapping_t_stat(values)

    assert result == pytest.approx(1.4638501094228)


def test_top_quintile_turnover_uses_ranked_top_bucket() -> None:
    rows = []
    for trade_date, scores in (
        (date(2024, 1, 2), {"A": 5, "B": 4, "C": 3, "D": 2, "E": 1}),
        (date(2024, 2, 1), {"A": 5, "B": 3, "C": 4, "D": 2, "E": 1}),
        (date(2024, 3, 1), {"E": 5, "B": 4, "C": 3, "D": 2, "A": 1}),
    ):
        for ts_code, value in scores.items():
            rows.append({"trade_date": trade_date, "ts_code": ts_code, "factor_value": value})

    assert top_quintile_turnover(rows, higher_is_better=True) == pytest.approx(0.5)


def test_estimate_runtime_seconds_scales_factors_months_and_horizons() -> None:
    assert estimate_runtime_seconds(
        calibration_seconds=10,
        calibration_factors=2,
        calibration_months=5,
        total_factors=20,
        total_months=50,
        horizons=4,
    ) == pytest.approx(4000)


def test_stable_pearson_matches_existing_pearson_for_regular_values() -> None:
    xs = [1.2, 2.4, 3.1, 4.9, 6.0]
    ys = [-0.03, 0.01, 0.04, 0.02, 0.08]

    result = prep_service._stable_pearson(prep_service.np.asarray(xs), prep_service.np.asarray(ys))

    assert result == pytest.approx(factor_service._pearson(xs, ys), abs=1e-12)


def test_raw_pearson_diagnostic_handles_extreme_zoo_values_without_overflow() -> None:
    raw_values = prep_service.np.asarray([1.0e160, -1.0e160, 7.5e159, -6.0e159, 2.0e159])
    raw_returns = prep_service.np.asarray([0.01, -0.02, 0.03, -0.01, 0.02])
    signal = prep_service._raw_pearson_signal(raw_values)

    assert signal is not None
    assert prep_service.np.isfinite(signal).all()
    assert prep_service._stable_pearson(signal, raw_returns) is not None


def test_full_history_unit_plan_uses_factor_batches_not_windows() -> None:
    units = prep_service._unit_plan(
        group_key="g",
        factor_ids=["a", "b", "c", "d", "e"],
        window_start=date(2024, 1, 1),
        window_end=date(2024, 12, 31),
        horizons=(20,),
        max_symbols=0,
        factor_batch_size=2,
        window_months=6,
        architecture="full_history",
    )

    assert len(units) == 3
    assert all("full-history" in str(unit["entity_id"]) for unit in units)
    assert [unit["metadata"]["factor_ids"] for unit in units] == [["a", "b"], ["c", "d"], ["e"]]


def test_window_unit_plan_keeps_legacy_window_batch_shape() -> None:
    units = prep_service._unit_plan(
        group_key="g",
        factor_ids=["a", "b", "c"],
        window_start=date(2024, 1, 1),
        window_end=date(2024, 12, 31),
        horizons=(20,),
        max_symbols=0,
        factor_batch_size=2,
        window_months=6,
        architecture="window",
    )

    assert len(units) == 4
    assert sum(1 for unit in units if "window-001" in str(unit["entity_id"])) == 2
    assert sum(1 for unit in units if "window-002" in str(unit["entity_id"])) == 2


def test_factor_operator_names_falls_back_to_compute_body_for_see_body_formula() -> None:
    candidate = prep_service._candidate_from_id("gtja191_119")

    operators = prep_service._factor_operator_names(candidate)

    assert {"ts_corr", "ts_mean", "decay_linear", "rank"}.issubset(set(operators))
