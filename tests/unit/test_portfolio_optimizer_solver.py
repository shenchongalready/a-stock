from __future__ import annotations

import builtins

import numpy as np
import pytest

from src.quant.portfolio_optimizer.solver import (
    OptimizerDependencyError,
    OptimizerSettings,
    annual_te_to_period,
    solve_mean_variance_portfolio,
)
from src.quant.portfolio_optimizer import solver as solver_module


pytestmark = pytest.mark.unit


def _inputs() -> dict[str, object]:
    return {
        "alpha": [0.08, 0.04, 0.01],
        "exposures": np.asarray([[1.0, 0.2], [0.4, 1.1], [-0.3, 0.7]]),
        "factor_covariance": np.asarray([[0.040, 0.006], [0.006, 0.090]]),
        "specific_variance": [0.010, 0.020, 0.015],
        "benchmark_weights": [0.34, 0.33, 0.33],
        "previous_weights": [0.34, 0.33, 0.33],
        "factor_names": ["style:size", "industry:bank"],
    }


def test_opt2_feasible_solution_satisfies_post_checks() -> None:
    result = solve_mean_variance_portfolio(
        **_inputs(),
        settings=OptimizerSettings(
            max_weight=0.70,
            cash_min=0.0,
            cash_max=0.0,
            turnover_max=2.0,
            te_max_annual=1.0,
            style_active_bound=1.0,
            industry_active_bound=1.0,
            risk_aversion=1.0,
        ),
    )

    assert result["status"] == "optimal"
    assert sum(result["weights"]) == pytest.approx(1.0, abs=1e-6)
    assert result["diagnostics"]["violations"] == []
    assert result["diagnostics"]["checks"]["tracking_error_annual"] <= 1.0 + 1e-6
    assert result["diagnostics"]["checks"]["turnover"] <= 2.0 + 1e-6


def test_opt2_max_weight_boundary_is_enforced() -> None:
    result = solve_mean_variance_portfolio(
        **_inputs(),
        settings=OptimizerSettings(
            max_weight=0.50,
            cash_min=0.0,
            cash_max=0.0,
            turnover_max=2.0,
            te_max_annual=2.0,
            style_active_bound=1.0,
            industry_active_bound=1.0,
            risk_aversion=0.1,
        ),
    )

    assert result["status"] == "optimal"
    assert max(result["weights"]) <= 0.5 + 1e-6
    assert "max_weight" in result["diagnostics"]["binding_constraints"]


def test_opt2_infeasible_precheck_does_not_fabricate_weights() -> None:
    result = solve_mean_variance_portfolio(
        **_inputs(),
        settings=OptimizerSettings(max_weight=0.20, cash_min=0.0, cash_max=0.0),
    )

    assert result["status"] == "infeasible"
    assert result["weights"] == []
    assert result["diagnostics"]["infeasible_reasons"][0]["constraint"] == "max_weight"


def test_opt2_infeasible_solver_returns_slack_diagnostics() -> None:
    data = _inputs()
    data["previous_weights"] = [1.0, 0.0, 0.0]

    result = solve_mean_variance_portfolio(
        **data,
        settings=OptimizerSettings(
            max_weight=0.70,
            cash_min=0.0,
            cash_max=0.0,
            turnover_max=0.01,
            te_max_annual=2.0,
            style_active_bound=1.0,
            industry_active_bound=1.0,
        ),
    )

    assert result["status"] == "infeasible"
    assert result["weights"] == []
    diagnostics = result["diagnostics"]["infeasible_reasons"]
    assert any(item["constraint"] == "turnover" and item["required_slack"] > 0 for item in diagnostics)


def test_opt2_annual_te_conversion_matches_daily_covariance_period() -> None:
    assert annual_te_to_period(0.08, 252.0) == pytest.approx(0.08 / np.sqrt(252.0))


def test_opt2_turnover_cost_zero_matches_existing_solution() -> None:
    result = solve_mean_variance_portfolio(
        **_inputs(),
        settings=OptimizerSettings(
            max_weight=0.70,
            cash_min=0.0,
            cash_max=0.0,
            turnover_max=2.0,
            te_max_annual=2.0,
            style_active_bound=1.0,
            industry_active_bound=1.0,
            risk_aversion=0.05,
            turnover_cost=0.0,
        ),
    )

    assert result["status"] == "optimal"
    assert result["weights"] == pytest.approx([0.70, 0.30, 0.0], abs=1e-6)
    assert result["diagnostics"]["checks"]["turnover_cost"] == pytest.approx(0.0)


def test_tca4_default_off_ignores_tca_inputs_and_preserves_solution() -> None:
    settings = OptimizerSettings(
        max_weight=0.70,
        cash_min=0.0,
        cash_max=0.0,
        turnover_max=2.0,
        te_max_annual=2.0,
        style_active_bound=1.0,
        industry_active_bound=1.0,
        risk_aversion=0.05,
        turnover_cost=0.0,
        tca_cost_mode="off",
        tca_participation_constraint="off",
    )

    base = solve_mean_variance_portfolio(**_inputs(), settings=settings)
    with_unused_tca = solve_mean_variance_portfolio(
        **_inputs(),
        settings=settings,
        tca_adv_notional=[1_000_000.0, 2_000_000.0, 3_000_000.0],
        tca_sigma=[0.50, 0.40, 0.30],
        tca_aum=999_000_000.0,
    )

    assert with_unused_tca["status"] == base["status"] == "optimal"
    assert with_unused_tca["weights"] == pytest.approx(base["weights"], abs=1e-12)
    assert with_unused_tca["diagnostics"]["checks"] == pytest.approx(base["diagnostics"]["checks"], abs=1e-12)
    assert all(not key.startswith("tca_") for key in with_unused_tca["diagnostics"]["checks"])
    assert "dcp" not in with_unused_tca["diagnostics"]


def test_tca4_cost_aware_objective_is_dcp_and_reports_impact_cost() -> None:
    result = solve_mean_variance_portfolio(
        **_inputs(),
        settings=OptimizerSettings(
            max_weight=0.70,
            cash_min=0.0,
            cash_max=0.0,
            turnover_max=2.0,
            te_max_annual=2.0,
            style_active_bound=1.0,
            industry_active_bound=1.0,
            risk_aversion=0.05,
            turnover_cost=0.0,
            tca_cost_mode="on",
            tca_participation_constraint="off",
            tca_impact_coefficient=0.5,
        ),
        tca_adv_notional=[100_000_000.0, 100_000_000.0, 100_000_000.0],
        tca_sigma=[0.02, 0.02, 0.02],
        tca_aum=10_000_000.0,
    )

    assert result["status"] == "optimal"
    assert result["diagnostics"]["dcp"] is True
    checks = result["diagnostics"]["checks"]
    assert checks["tca_cost_mode"] == "on"
    assert checks["tca_impact_cost_rate"] > 0
    assert checks["tca_impact_coefficient_status"] == "research_prior"


def test_tca4_participation_constraint_is_enforced() -> None:
    result = solve_mean_variance_portfolio(
        **_inputs(),
        settings=OptimizerSettings(
            max_weight=0.70,
            cash_min=0.0,
            cash_max=0.0,
            turnover_max=2.0,
            te_max_annual=2.0,
            style_active_bound=1.0,
            industry_active_bound=1.0,
            risk_aversion=0.05,
            turnover_cost=0.0,
            tca_cost_mode="off",
            tca_participation_constraint="on",
            tca_participation_cap=0.02,
        ),
        tca_adv_notional=[100_000_000.0, 100_000_000.0, 100_000_000.0],
        tca_aum=10_000_000.0,
    )

    assert result["status"] == "optimal"
    assert result["diagnostics"]["dcp"] is True
    assert result["diagnostics"]["checks"]["tca_participation_max"] <= 0.02 + 1e-6
    assert "tca_participation" not in result["diagnostics"]["violations"]


def test_tca4_participation_infeasible_does_not_fabricate_weights() -> None:
    data = _inputs()
    data["previous_weights"] = [0.0, 0.0, 0.0]
    result = solve_mean_variance_portfolio(
        **data,
        settings=OptimizerSettings(
            max_weight=0.70,
            cash_min=0.0,
            cash_max=0.0,
            turnover_max=2.0,
            tca_cost_mode="off",
            tca_participation_constraint="on",
            tca_participation_cap=0.01,
        ),
        tca_adv_notional=[1_000_000.0, 1_000_000.0, 1_000_000.0],
        tca_aum=100_000_000.0,
    )

    assert result["status"] == "infeasible"
    assert result["weights"] == []
    assert any(item["constraint"] == "tca_participation" for item in result["diagnostics"]["infeasible_reasons"])


def test_opt2_positive_turnover_cost_reduces_turnover() -> None:
    common = dict(
        **_inputs(),
        settings=OptimizerSettings(
            max_weight=0.70,
            cash_min=0.0,
            cash_max=0.0,
            turnover_max=2.0,
            te_max_annual=2.0,
            style_active_bound=1.0,
            industry_active_bound=1.0,
            risk_aversion=0.05,
            turnover_cost=0.0,
        ),
    )
    no_cost = solve_mean_variance_portfolio(**common)
    with_cost = solve_mean_variance_portfolio(
        **{**common, "settings": OptimizerSettings(**{**common["settings"].__dict__, "turnover_cost": 0.05})}
    )

    assert no_cost["status"] == "optimal"
    assert with_cost["status"] == "optimal"
    assert with_cost["diagnostics"]["checks"]["turnover"] < no_cost["diagnostics"]["checks"]["turnover"]


def test_opt2_osqp_reports_te_but_does_not_reject_solution() -> None:
    result = solve_mean_variance_portfolio(
        **_inputs(),
        settings=OptimizerSettings(
            solver="osqp",
            max_weight=0.70,
            cash_min=0.0,
            cash_max=0.0,
            turnover_max=2.0,
            te_max_annual=0.0001,
            style_active_bound=1.0,
            industry_active_bound=1.0,
            risk_aversion=1.0,
            constraint_tol=1e-4,
        ),
    )

    assert result["status"] == "optimal"
    assert result["diagnostics"]["te_enforced"] is False
    assert result["diagnostics"]["tracking_error_enforced"] is False
    assert result["diagnostics"]["checks"]["tracking_error_annual"] > 0.0001
    assert "tracking_error" not in result["diagnostics"]["violations"]


def test_opt2_clarabel_keeps_te_hard_constraint() -> None:
    result = solve_mean_variance_portfolio(
        **_inputs(),
        settings=OptimizerSettings(
            max_weight=0.70,
            cash_min=0.0,
            cash_max=0.0,
            turnover_max=2.0,
            te_max_annual=0.0001,
            style_active_bound=1.0,
            industry_active_bound=1.0,
            risk_aversion=1.0,
        ),
    )

    assert result["status"] == "optimal"
    assert result["diagnostics"]["te_enforced"] is True
    assert result["diagnostics"]["checks"]["tracking_error_annual"] <= 0.0001 + 1e-6
    assert "tracking_error" not in result["diagnostics"]["violations"]


def test_opt2_lazy_import_reports_missing_optional_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = builtins.__import__

    def fake_import(name: str, *args, **kwargs):
        if name == "cvxpy":
            raise ImportError("missing cvxpy")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    with pytest.raises(OptimizerDependencyError, match="optional dependencies"):
        solver_module._cvxpy()
