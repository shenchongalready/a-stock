from __future__ import annotations

import inspect

import pytest

import src.quant.risk_model.neutralization as neutralization_module
from src.config import risk_model_config as risk_cfg
from src.quant.risk_model.neutralization import neutralize_signal_by_risk_exposures, risk_model_neutralization_factor_names


pytestmark = pytest.mark.unit


FACTORS = ["country", "industry:801010.SI", "industry:801020.SI", "style:size", "style:beta"]


def _rows() -> list[dict[str, object]]:
    specs = [
        ("000001.SZ", "801010.SI", 100.0, -1.20, 0.80, 0.030),
        ("000002.SZ", "801010.SI", 180.0, -0.80, -0.30, -0.015),
        ("000003.SZ", "801010.SI", 260.0, -0.20, 1.10, 0.012),
        ("000004.SZ", "801010.SI", 340.0, 0.40, -0.70, -0.021),
        ("000005.SZ", "801020.SI", 130.0, -1.00, -0.90, 0.018),
        ("000006.SZ", "801020.SI", 210.0, -0.40, 0.50, -0.014),
        ("000007.SZ", "801020.SI", 290.0, 0.30, -1.20, 0.016),
        ("000008.SZ", "801020.SI", 370.0, 0.90, 0.20, -0.010),
        ("000009.SZ", "801020.SI", 450.0, 1.30, -0.40, 0.009),
    ]
    rows: list[dict[str, object]] = []
    for code, industry, mcap, size, beta, idiosyncratic_signal in specs:
        exposures = {
            "country": 1.0,
            "industry:801010.SI": 1.0 if industry == "801010.SI" else 0.0,
            "industry:801020.SI": 1.0 if industry == "801020.SI" else 0.0,
            "style:size": size,
            "style:beta": beta,
        }
        signal = 0.7 + 0.4 * exposures["industry:801010.SI"] - 0.2 * exposures["industry:801020.SI"]
        signal += 0.8 * size - 0.3 * beta + idiosyncratic_signal
        rows.append({"ts_code": code, "mcap": mcap, "signal": signal, "exposures": exposures})
    return rows


def test_n1_neutralized_signal_has_zero_cap_weighted_risk_exposure() -> None:
    result = neutralize_signal_by_risk_exposures(_rows(), factor_names=FACTORS)

    residual_exposure = result["diagnostics"]["residual_factor_exposure"]
    for factor in FACTORS:
        assert residual_exposure[factor] == pytest.approx(0.0, abs=1e-12)
    assert result["diagnostics"]["residual_weighted_mean"] == pytest.approx(0.0, abs=1e-12)
    assert result["diagnostics"]["weight_method"] == "market_cap"
    assert result["diagnostics"]["pit_alignment"] == "same-day signal neutralized by same-day risk exposures"
    assert result["diagnostics"]["factor_r2"]["style:size"] is not None


def test_n1_pure_factor_signal_projects_to_zero_residual() -> None:
    rows = []
    for row in _rows():
        exposures = row["exposures"]
        assert isinstance(exposures, dict)
        signal = 1.2 * exposures["country"]
        signal += 0.5 * exposures["industry:801010.SI"] - 0.3 * exposures["industry:801020.SI"]
        signal += 0.9 * exposures["style:size"] - 0.4 * exposures["style:beta"]
        rows.append({**row, "signal": signal})

    result = neutralize_signal_by_risk_exposures(rows, factor_names=FACTORS)

    assert result["diagnostics"]["weighted_r2"] == pytest.approx(1.0, abs=1e-12)
    for row in result["rows"]:
        assert row["neutralized_signal"] == pytest.approx(0.0, abs=1e-12)


def test_n1_neutralization_kernel_does_not_import_risk_forecast_layer() -> None:
    source = inspect.getsource(neutralization_module).lower()

    assert "factor_covariance" not in source
    assert "specific_risk" not in source
    assert "np.cov" not in source


def test_n2b_full_preset_includes_country_industries_and_all_styles() -> None:
    selection = risk_model_neutralization_factor_names(
        industries=("801010.SI", "801020.SI"),
        preset="full",
    )

    assert selection["preset"] == "full"
    assert selection["factor_names"][:3] == ["country", "industry:801010.SI", "industry:801020.SI"]
    assert selection["always_included"] == ["country", "industry"]
    assert selection["style_factors"] == list(risk_cfg.RISK_MODEL_CNE5_STYLE_FACTORS)
    assert set(risk_cfg.RISK_MODEL_NEUTRALIZATION_FULL_STYLE_FACTORS) == set(risk_cfg.RISK_MODEL_CNE5_STYLE_FACTORS)
    assert selection["retained_style_factors"] == []
    for factor in risk_cfg.RISK_MODEL_CNE5_STYLE_FACTORS:
        assert f"style:{factor}" in selection["factor_names"]


def test_n2b_risk_preset_excludes_reward_styles_but_keeps_country_and_industry() -> None:
    selection = risk_model_neutralization_factor_names(
        industries=("801010.SI",),
        preset="risk",
    )

    assert selection["preset"] == "risk"
    assert "country" in selection["factor_names"]
    assert "industry:801010.SI" in selection["factor_names"]
    assert selection["style_factors"] == list(risk_cfg.RISK_MODEL_NEUTRALIZATION_RISK_STYLE_FACTORS)
    for factor in risk_cfg.RISK_MODEL_NEUTRALIZATION_RISK_STYLE_FACTORS:
        assert f"style:{factor}" in selection["factor_names"]
    for factor in risk_cfg.RISK_MODEL_NEUTRALIZATION_REWARD_STYLE_FACTORS:
        assert f"style:{factor}" not in selection["factor_names"]
        assert factor in selection["retained_style_factors"]
    assert "momentum" in selection["style_factors"]
    assert "momentum" not in selection["retained_style_factors"]


def test_n2b_risk_and_reward_styles_cover_all_cne5_styles() -> None:
    risk = set(risk_cfg.RISK_MODEL_NEUTRALIZATION_RISK_STYLE_FACTORS)
    reward = set(risk_cfg.RISK_MODEL_NEUTRALIZATION_REWARD_STYLE_FACTORS)

    assert risk | reward == set(risk_cfg.RISK_MODEL_CNE5_STYLE_FACTORS)
    assert risk & reward == set()


def test_n2b_custom_style_list_still_forces_country_and_industry() -> None:
    selection = risk_model_neutralization_factor_names(
        industries=("801010.SI",),
        preset="full",
        style_factors=("style:size", "growth", "size"),
    )

    assert selection["preset"] == "custom"
    assert selection["factor_names"][:2] == ["country", "industry:801010.SI"]
    assert selection["style_factors"] == ["size", "growth"]
    assert "style:size" in selection["factor_names"]
    assert "style:growth" in selection["factor_names"]
