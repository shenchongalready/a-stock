from __future__ import annotations

import pytest

from src.quant.attribution import link_attribution_periods


pytestmark = pytest.mark.unit


def _periods() -> list[dict[str, object]]:
    return [
        {
            "returns": {"active": 0.02},
            "factor_contributions": [
                {"factor": "style:size", "active": 0.01},
                {"factor": "style:value", "active": 0.005},
            ],
            "specific": {"active": 0.004},
            "residual": {"active": 0.001},
        },
        {
            "returns": {"active": -0.01},
            "factor_contributions": [
                {"factor": "style:size", "active": -0.003},
                {"factor": "style:value", "active": -0.002},
            ],
            "specific": {"active": -0.004},
            "residual": {"active": -0.001},
        },
    ]


def test_attr2_carino_linking_golden_reconciles_to_compounded_active_return() -> None:
    result = link_attribution_periods(_periods(), method="carino")

    assert result["method"] == "carino"
    assert result["linked_return"] == pytest.approx(0.0098)
    assert result["arithmetic_return_sum"] == pytest.approx(0.01)
    assert result["log_return_sum"] == pytest.approx(0.00975229144267827)
    assert result["final_linking_coefficient"] == pytest.approx(1.004892035641283)
    size, value = result["factor_contributions"]
    assert size["factor"] == "style:size"
    assert size["linked_active"] == pytest.approx(0.0069199004909407434)
    assert value["factor"] == "style:value"
    assert value["linked_active"] == pytest.approx(0.0029549751227351895)
    assert result["specific"]["linked_active"] == pytest.approx(-0.00005990049094072123)
    assert result["single_period_residual"]["linked_active"] == pytest.approx(-0.000014975122735180307)
    assert result["linking_residual"]["active"] == pytest.approx(0.0, abs=1e-15)
    assert result["linking_residual"]["within_tolerance"] is True
    assert result["reconciliation"]["linked_contribution_sum_with_linking_residual"] == pytest.approx(
        result["reconciliation"]["compounded_active_return"]
    )


def test_attr2_unknown_or_unimplemented_method_raises() -> None:
    with pytest.raises(ValueError, match="method must be carino"):
        link_attribution_periods(_periods(), method="log")

    with pytest.raises(ValueError, match="method must be carino"):
        link_attribution_periods(_periods(), method="unknown")


def test_attr2_reports_missing_periods_without_fabricating_contributions() -> None:
    periods = _periods()
    periods.append({"returns": {"active": 0.03}, "factor_contributions": [], "specific": {"active": 0.0}})

    result = link_attribution_periods(periods)

    assert result["coverage"]["input_periods"] == 3
    assert result["coverage"]["used_periods"] == 2
    assert result["coverage"]["missing"] == [
        {"index": 2, "fields": ["factor_contributions", "residual.active"]},
    ]
    assert result["linked_return"] == pytest.approx(0.0098)


def test_attr2_rejects_invalid_compounding_return() -> None:
    periods = _periods()
    periods[0]["returns"] = {"active": -1.0}

    with pytest.raises(ValueError, match="greater than -100%"):
        link_attribution_periods(periods)
