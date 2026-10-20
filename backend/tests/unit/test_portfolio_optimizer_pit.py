from __future__ import annotations

from datetime import date

import pytest

from src.config import risk_model_config as risk_cfg
from src.quant.portfolio_optimizer import pit, pit_inputs
from src.quant.portfolio_optimizer.solver import OptimizerSettings


pytestmark = pytest.mark.unit


def _codes() -> list[str]:
    return [f"000{i:03d}.SZ" for i in range(1, 17)]


def _factors() -> list[str]:
    return ["country", "industry:bank", "industry:tech"] + [f"style:{name}" for name in risk_cfg.RISK_MODEL_CNE5_STYLE_FACTORS]


def _settings() -> OptimizerSettings:
    return OptimizerSettings(
        max_weight=0.20,
        cash_min=0.0,
        cash_max=0.0,
        turnover_max=2.0,
        te_max_annual=10.0,
        style_active_bound=10.0,
        industry_active_bound=10.0,
        risk_aversion=0.1,
    )


def _patch_market(monkeypatch: pytest.MonkeyPatch, *, missing_style_code: str | None = None) -> None:
    codes = _codes()
    factors = _factors()
    decision = date(2026, 6, 16)

    monkeypatch.setattr(
        pit_inputs.pit_data_repository,
        "constituents_as_of",
        lambda index_code, as_of: [{"index_code": index_code, "ts_code": code, "weight": 100.0 / len(codes), "in_date": decision} for code in codes],
    )
    monkeypatch.setattr(
        pit.risk_model_repository,
        "factor_covariance_as_of",
        lambda as_of, exact=False: [
            {"trade_date": decision, "factor_i": factor, "factor_j": factor, "cov": 0.010 + idx * 0.0001}
            for idx, factor in enumerate(factors)
        ],
    )
    monkeypatch.setattr(
        pit.risk_model_repository,
        "specific_risk_as_of",
        lambda as_of, ts_codes=None, exact=False: [{"trade_date": decision, "ts_code": code, "var": 0.020} for code in (ts_codes or codes)],
    )

    def exposure_rows(as_of, ts_codes=None, exact=False):
        rows = []
        for code in ts_codes or codes:
            for idx, factor in enumerate(risk_cfg.RISK_MODEL_CNE5_STYLE_FACTORS):
                if code == missing_style_code and factor == "beta":
                    continue
                rows.append({"trade_date": decision, "ts_code": code, "factor": factor, "value": (idx + 1) * 0.01 + int(code[3:6]) * 0.001})
        return rows

    monkeypatch.setattr(pit.risk_model_repository, "factor_exposures_as_of", exposure_rows)
    monkeypatch.setattr(
        pit.risk_model_repository,
        "load_exposure_panel_context",
        lambda as_of, ts_codes=None: {
            code: {
                "mcap": 1000.0 + idx * 10.0,
                "industry_code": "bank" if idx % 2 == 0 else "tech",
                "industry_name": "Bank" if idx % 2 == 0 else "Tech",
            }
            for idx, code in enumerate(ts_codes or codes)
        },
    )


def test_opt3_pit_contract_and_risk_attribution(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_market(monkeypatch)
    codes = _codes()
    alpha = {code: idx * 0.01 for idx, code in enumerate(codes, start=1)}
    previous = {code: 1.0 / len(codes) for code in codes}

    result = pit.optimize_portfolio_as_of(
        as_of="2026-06-16",
        alpha_by_code=alpha,
        previous_weights=previous,
        benchmark_index_code="000300.SH",
        settings=_settings(),
    )

    assert result["status"] == "optimal"
    assert result["as_of"] == "2026-06-16"
    assert result["provenance"]["risk_forecast_date"] == "2026-06-16"
    assert result["provenance"]["specific_risk_date"] == "2026-06-16"
    assert result["provenance"]["style_exposure_max_date"] == "2026-06-16"
    assert result["neutralization"]["preset"] == "risk"
    assert "momentum" in result["neutralization"]["style_factors"]
    assert result["target_weights"]
    assert set(result["target_weights"][0]) >= {"ts_code", "weight", "benchmark_weight", "previous_weight", "alpha", "raw_alpha"}
    assert result["expected_te_annual"] is not None
    assert result["risk_decomposition"]["total_variance"] >= 0
    assert result["risk_decomposition"]["factor_variance"] is not None
    assert result["active_exposure"]["style"]
    assert result["active_exposure"]["industry"]
    assert result["feasibility"]["violations"] == []


def test_tca4_optimizer_off_does_not_load_liquidity(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_market(monkeypatch)
    codes = _codes()

    monkeypatch.setattr(pit, "build_tca_liquidity_snapshot", lambda *args, **kwargs: pytest.fail("TCA liquidity should not load when optimizer TCA is off"))
    result = pit.optimize_portfolio_as_of(
        as_of="2026-06-16",
        alpha_by_code={code: idx * 0.01 for idx, code in enumerate(codes, start=1)},
        previous_weights={code: 1.0 / len(codes) for code in codes},
        benchmark_index_code="000300.SH",
        settings=_settings(),
    )

    assert result["status"] == "optimal"
    assert "tca_optimizer" not in result
    assert "tca_optimizer" not in result["provenance"]


def test_tca4_cost_aware_pit_uses_batch_liquidity_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_market(monkeypatch)
    codes = _codes()
    calls: list[dict[str, object]] = []

    def fake_snapshot(**kwargs):
        calls.append(kwargs)
        return {
            "settings": {"impact_coefficient": 0.5, "participation_cap": 0.10, "source": "test"},
            "rows": [
                {
                    "ts_code": code,
                    "tradable": {"is_tradable": True},
                    "liquidity": {"adv_notional": 100_000_000.0, "sigma": 0.02},
                }
                for code in kwargs["universe"]
            ],
        }

    monkeypatch.setattr(pit, "build_tca_liquidity_snapshot", fake_snapshot)
    settings = OptimizerSettings(**{**_settings().__dict__, "tca_cost_mode": "on", "tca_participation_constraint": "on"})
    result = pit.optimize_portfolio_as_of(
        as_of="2026-06-16",
        alpha_by_code={code: idx * 0.01 for idx, code in enumerate(codes, start=1)},
        previous_weights={code: 1.0 / len(codes) for code in codes},
        benchmark_index_code="000300.SH",
        settings=settings,
        aum=10_000_000.0,
    )

    assert result["status"] == "optimal"
    assert len(calls) == 1
    assert calls[0]["aum"] == 10_000_000.0
    assert result["aum"] == 10_000_000.0
    assert result["tca_optimizer"]["mode"] == "cost_aware"
    assert result["tca_optimizer"]["parameters"]["source"] == "test"
    assert result["tca_optimizer"]["checks"]["tca_participation_max"] <= 0.10 + 1e-6


def test_opt3_annualized_te_uses_governed_trading_days(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_market(monkeypatch)
    codes = _codes()
    settings = _settings()
    settings = OptimizerSettings(**{**settings.__dict__, "trading_days_per_year": 100.0})

    result = pit.optimize_portfolio_as_of(
        as_of="2026-06-16",
        alpha_by_code={code: idx * 0.01 for idx, code in enumerate(codes, start=1)},
        previous_weights={code: 1.0 / len(codes) for code in codes},
        benchmark_index_code="000300.SH",
        settings=settings,
    )

    assert result["status"] == "optimal"
    assert result["expected_te_annual"] == pytest.approx(result["risk_decomposition"]["tracking_error_annual"])
    assert result["expected_te_annual"] != pytest.approx(result["risk_decomposition"]["tracking_error_annual"] * (252.0 / 100.0) ** 0.5)


def test_opt3_missing_exposure_is_reported_without_fabrication(monkeypatch: pytest.MonkeyPatch) -> None:
    missing_code = _codes()[0]
    _patch_market(monkeypatch, missing_style_code=missing_code)
    codes = _codes()

    result = pit.optimize_portfolio_as_of(
        as_of="2026-06-16",
        alpha_by_code={code: idx * 0.01 for idx, code in enumerate(codes, start=1)},
        previous_weights={code: 1.0 / len(codes) for code in codes},
        benchmark_index_code="000300.SH",
        settings=_settings(),
    )

    assert result["status"] == "optimal"
    assert result["missing"]["missing_factor_exposure"]["count"] == 1
    assert result["missing"]["missing_factor_exposure"]["samples"] == [missing_code]
    assert all(row["ts_code"] != missing_code for row in result["target_weights"])


def test_opt3_requires_previous_weights_instead_of_defaulting(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_market(monkeypatch)

    result = pit.optimize_portfolio_as_of(
        as_of="2026-06-16",
        alpha_by_code={code: 0.01 for code in _codes()},
        previous_weights={},
        benchmark_index_code="000300.SH",
        settings=_settings(),
    )

    assert result["status"] == "insufficient_data"
    assert result["target_weights"] == []
    assert result["missing"]["empty_universe"]["count"] == 0
