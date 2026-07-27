from __future__ import annotations

from datetime import date, timedelta

import pytest

from src.config import risk_model_config as risk_cfg
from src.quant.risk_model.vra import (
    apply_vra_scaling_to_covariance_rows,
    factor_covariance_bias_observations,
    factor_covariance_bias_summary,
    vra_lambda_panel,
    vra_lambdas_from_bias_observations,
)
from src.services.factor import risk_model_vra_service


pytestmark = pytest.mark.unit


def test_vra_bias_observation_uses_prior_covariance_not_same_day() -> None:
    factor_returns = [
        {"trade_date": date(2026, 1, 2), "factor": "country", "ret": 2.0},
        {"trade_date": date(2026, 1, 2), "factor": "style:size", "ret": 3.0},
        {"trade_date": date(2026, 1, 2), "factor": "industry:bank", "ret": 4.0},
    ]
    covariance_rows = [
        {"trade_date": date(2026, 1, 1), "factor_i": "country", "factor_j": "country", "cov": 1.0},
        {"trade_date": date(2026, 1, 1), "factor_i": "style:size", "factor_j": "style:size", "cov": 9.0},
        {"trade_date": date(2026, 1, 1), "factor_i": "industry:bank", "factor_j": "industry:bank", "cov": 16.0},
        {"trade_date": date(2026, 1, 2), "factor_i": "country", "factor_j": "country", "cov": 4.0},
        {"trade_date": date(2026, 1, 2), "factor_i": "style:size", "factor_j": "style:size", "cov": 36.0},
        {"trade_date": date(2026, 1, 2), "factor_i": "industry:bank", "factor_j": "industry:bank", "cov": 64.0},
    ]

    observations = factor_covariance_bias_observations(factor_returns, covariance_rows)

    assert len(observations) == 1
    observation = observations[0]
    assert observation["trade_date"] == date(2026, 1, 2)
    assert observation["forecast_date"] == date(2026, 1, 1)
    assert observation["csv"]["country"] == pytest.approx(2.0)
    assert observation["csv"]["style"] == pytest.approx(1.0)
    assert observation["csv"]["industry"] == pytest.approx(1.0)
    assert observation["csv"]["global"] == pytest.approx(((4.0 + 1.0 + 1.0) / 3.0) ** 0.5)
    assert observation["counts"] == {"global": 3, "country": 1, "style": 1, "industry": 1}


def test_vra_lambda_uses_only_prior_observations_and_defaults_to_one() -> None:
    observations = [
        {"trade_date": date(2026, 1, 2), "csv": {"global": 2.0, "country": 1.0, "style": 1.0, "industry": 1.0}},
        {"trade_date": date(2026, 1, 3), "csv": {"global": 3.0, "country": 1.0, "style": 1.0, "industry": 1.0}},
    ]

    lambdas = vra_lambdas_from_bias_observations(observations, halflife=42)

    assert lambdas[0]["trade_date"] == date(2026, 1, 2)
    assert lambdas[0]["lambda"]["global"] == pytest.approx(1.0)
    assert lambdas[0]["prior_observations"]["global"] == 0
    assert lambdas[1]["trade_date"] == date(2026, 1, 3)
    assert lambdas[1]["lambda"]["global"] == pytest.approx(2.0)
    assert lambdas[1]["lambda"]["country"] == pytest.approx(1.0)
    assert lambdas[1]["prior_observations"]["global"] == 1


def test_vra_lambda_respects_trailing_window() -> None:
    observations = [
        {"trade_date": date(2026, 1, 1), "csv": {"global": 3.0, "country": 1.0, "style": 1.0, "industry": 1.0}},
        {"trade_date": date(2026, 1, 10), "csv": {"global": 1.0, "country": 1.0, "style": 1.0, "industry": 1.0}},
    ]

    lambdas = vra_lambdas_from_bias_observations(observations, halflife=42, trailing_window_days=3)

    assert lambdas[1]["lambda"]["global"] == pytest.approx(1.0)
    assert lambdas[1]["prior_observations"]["global"] == 0


def test_vra_lambda_is_one_when_perfectly_calibrated() -> None:
    observations = [
        {"trade_date": date(2026, 1, 1) + timedelta(days=idx), "csv": {"global": 1.0, "country": 1.0, "style": 1.0, "industry": 1.0}}
        for idx in range(5)
    ]

    lambdas = vra_lambdas_from_bias_observations(observations, halflife=42)

    assert all(row["lambda"]["global"] == pytest.approx(1.0) for row in lambdas)
    assert all(row["lambda"]["industry"] == pytest.approx(1.0) for row in lambdas)


def test_vra_lambda_rises_when_bias_is_persistently_underforecast() -> None:
    observations = [
        {"trade_date": date(2026, 1, 1) + timedelta(days=idx), "csv": {"global": 1.25, "country": 1.0, "style": 1.0, "industry": 1.4}}
        for idx in range(6)
    ]

    lambdas = vra_lambdas_from_bias_observations(observations, halflife=42)

    assert lambdas[-1]["lambda"]["global"] > 1.0
    assert lambdas[-1]["lambda"]["industry"] > lambdas[-1]["lambda"]["global"]
    assert lambdas[-1]["lambda"]["country"] == pytest.approx(1.0)


def test_vra_lambda_panel_uses_governed_default_halflife() -> None:
    panel = vra_lambda_panel(
        factor_returns=[{"trade_date": date(2026, 1, 2), "factor": "country", "ret": 1.0}],
        covariance_rows=[{"trade_date": date(2026, 1, 1), "factor_i": "country", "factor_j": "country", "cov": 1.0}],
    )

    assert panel["halflife"] == risk_cfg.RISK_MODEL_VRA_HALFLIFE_DAYS == 42
    assert panel["observations"][0]["pit"] == "uses latest covariance forecast_date < trade_date"
    assert panel["lambdas"][0]["lambda"]["global"] == pytest.approx(1.0)


def test_vra_production_defaults_to_industry_block() -> None:
    assert risk_cfg.RISK_MODEL_VRA_MODE == "block"
    assert risk_cfg.RISK_MODEL_VRA_BLOCKS == ("industry",)


def test_vra_off_mode_returns_exact_covariance_copy() -> None:
    rows = [{"trade_date": date(2026, 1, 3), "factor_i": "country", "factor_j": "country", "cov": 2.0}]

    scaled = apply_vra_scaling_to_covariance_rows(
        rows,
        [{"trade_date": date(2026, 1, 3), "lambda": {"global": 2.0}}],
        mode="off",
    )

    assert scaled == rows
    assert scaled is not rows


def test_vra_global_mode_scales_covariance_by_lambda_squared() -> None:
    rows = [
        {"trade_date": date(2026, 1, 3), "factor_i": "country", "factor_j": "country", "cov": 2.0},
        {"trade_date": date(2026, 1, 3), "factor_i": "country", "factor_j": "style:size", "cov": 0.5},
    ]

    scaled = apply_vra_scaling_to_covariance_rows(
        rows,
        [{"trade_date": date(2026, 1, 3), "lambda": {"global": 1.5}}],
        mode="global",
    )

    assert scaled[0]["cov"] == pytest.approx(2.0 * 1.5 * 1.5)
    assert scaled[1]["cov"] == pytest.approx(0.5 * 1.5 * 1.5)
    assert scaled[0]["base_cov"] == 2.0
    assert scaled[0]["vra_mode"] == "global"


def test_vra_block_mode_scales_by_factor_block_without_touching_specific_risk() -> None:
    rows = [
        {"trade_date": date(2026, 1, 3), "factor_i": "country", "factor_j": "country", "cov": 2.0},
        {"trade_date": date(2026, 1, 3), "factor_i": "style:size", "factor_j": "style:size", "cov": 3.0},
        {"trade_date": date(2026, 1, 3), "factor_i": "industry:bank", "factor_j": "industry:bank", "cov": 4.0},
        {"trade_date": date(2026, 1, 3), "factor_i": "style:size", "factor_j": "industry:bank", "cov": 5.0},
    ]

    scaled = apply_vra_scaling_to_covariance_rows(
        rows,
        [{"trade_date": date(2026, 1, 3), "lambda": {"country": 1.0, "style": 1.2, "industry": 1.4}}],
        mode="block",
        active_blocks=("country", "style", "industry"),
    )

    assert scaled[0]["cov"] == pytest.approx(2.0)
    assert scaled[1]["cov"] == pytest.approx(3.0 * 1.2 * 1.2)
    assert scaled[2]["cov"] == pytest.approx(4.0 * 1.4 * 1.4)
    assert scaled[3]["cov"] == pytest.approx(5.0 * 1.2 * 1.4)


def test_vra_block_mode_defaults_to_industry_only() -> None:
    rows = [
        {"trade_date": date(2026, 1, 3), "factor_i": "country", "factor_j": "country", "cov": 2.0},
        {"trade_date": date(2026, 1, 3), "factor_i": "style:size", "factor_j": "style:size", "cov": 3.0},
        {"trade_date": date(2026, 1, 3), "factor_i": "industry:bank", "factor_j": "industry:bank", "cov": 4.0},
        {"trade_date": date(2026, 1, 3), "factor_i": "style:size", "factor_j": "industry:bank", "cov": 5.0},
    ]

    scaled = apply_vra_scaling_to_covariance_rows(
        rows,
        [{"trade_date": date(2026, 1, 3), "lambda": {"country": 1.8, "style": 1.2, "industry": 1.4}}],
        mode="block",
    )

    assert risk_cfg.RISK_MODEL_VRA_BLOCKS == ("industry",)
    assert scaled[0]["cov"] == pytest.approx(2.0)
    assert scaled[1]["cov"] == pytest.approx(3.0)
    assert scaled[2]["cov"] == pytest.approx(4.0 * 1.4 * 1.4)
    assert scaled[3]["cov"] == pytest.approx(5.0 * 1.4)


def test_vra_block_mode_can_scale_industry_and_style_without_country() -> None:
    rows = [
        {"trade_date": date(2026, 1, 3), "factor_i": "country", "factor_j": "country", "cov": 2.0},
        {"trade_date": date(2026, 1, 3), "factor_i": "style:size", "factor_j": "industry:bank", "cov": 5.0},
    ]

    scaled = apply_vra_scaling_to_covariance_rows(
        rows,
        [{"trade_date": date(2026, 1, 3), "lambda": {"country": 1.8, "style": 1.2, "industry": 1.4}}],
        mode="block",
        active_blocks=("industry", "style"),
    )

    assert scaled[0]["cov"] == pytest.approx(2.0)
    assert scaled[1]["cov"] == pytest.approx(5.0 * 1.2 * 1.4)


def test_vra_bias_summary_reflects_scaled_forecast() -> None:
    factor_returns = [{"trade_date": date(2026, 1, 2), "factor": "industry:bank", "ret": 2.0}]
    base_covariance = [{"trade_date": date(2026, 1, 1), "factor_i": "industry:bank", "factor_j": "industry:bank", "cov": 1.0}]
    scaled_covariance = apply_vra_scaling_to_covariance_rows(
        base_covariance,
        [{"trade_date": date(2026, 1, 1), "lambda": {"industry": 2.0}}],
        mode="block",
    )

    base = factor_covariance_bias_summary(factor_returns, base_covariance)
    scaled = factor_covariance_bias_summary(factor_returns, scaled_covariance)

    assert base["by_block"]["industry"]["std"] == pytest.approx(0.0)
    assert base["records"][0]["z"] == pytest.approx(2.0)
    assert scaled["records"][0]["z"] == pytest.approx(1.0)


def test_production_vra_layer_scales_only_industry(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_covariance(rows):
        forecast_date = max(row["trade_date"] for row in rows)
        return {
            "covariance_rows": [
                {"factor_i": "country", "factor_j": "country", "cov": 1.0, "trade_date": forecast_date},
                {"factor_i": "style:size", "factor_j": "style:size", "cov": 1.0, "trade_date": forecast_date},
                {"factor_i": "industry:bank", "factor_j": "industry:bank", "cov": 1.0, "trade_date": forecast_date},
            ]
        }

    monkeypatch.setattr(risk_model_vra_service, "factor_covariance", fake_covariance)
    factor_history = [
        {"trade_date": date(2026, 1, day), "factor": "country", "ret": 1.0}
        for day in range(1, 5)
    ] + [
        {"trade_date": date(2026, 1, day), "factor": "style:size", "ret": 1.0}
        for day in range(1, 5)
    ] + [
        {"trade_date": date(2026, 1, day), "factor": "industry:bank", "ret": 2.0}
        for day in range(1, 5)
    ]
    covariance_result = {
        "covariance_rows": [
            {"factor_i": "country", "factor_j": "country", "cov": 5.0},
            {"factor_i": "style:size", "factor_j": "style:size", "cov": 7.0},
            {"factor_i": "industry:bank", "factor_j": "industry:bank", "cov": 11.0},
        ],
        "diagnostics": {"status": "ok"},
    }

    result = risk_model_vra_service.apply_vra_to_factor_covariance_result(date(2026, 1, 5), covariance_result, factor_history)
    rows = {(row["factor_i"], row["factor_j"]): row["cov"] for row in result["covariance_rows"]}

    assert rows[("country", "country")] == pytest.approx(5.0)
    assert rows[("style:size", "style:size")] == pytest.approx(7.0)
    assert rows[("industry:bank", "industry:bank")] > 11.0
    assert result["diagnostics"]["vra"]["mode"] == "block"
    assert result["diagnostics"]["vra"]["blocks"] == ["industry"]
