from __future__ import annotations

from datetime import date

import pytest

from src.quant.attribution import build_attribution_report


pytestmark = pytest.mark.unit


def test_attr3_pit_report_uses_lagged_exposures_and_reconciles(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.quant.attribution import pit

    calls: dict[str, object] = {}
    exposure_date = date(2026, 6, 15)
    return_date = date(2026, 6, 16)

    # PA-5-5: build_attribution_report now range-batches its inputs; mock the batched repo
    # methods (data grouped by trade_date) instead of the retired per-day reads.
    monkeypatch.setattr(pit.risk_model_repository, "open_trade_dates", lambda *, start_date, end_date: [return_date])
    monkeypatch.setattr(pit.risk_model_repository, "previous_trade_date", lambda as_of: exposure_date)

    monkeypatch.setattr(
        pit.risk_model_repository, "factor_returns_between",
        lambda *, start_date, end_date: [
            {"trade_date": return_date, "factor": "country", "ret": 0.001},
            {"trade_date": return_date, "factor": "industry:bank", "ret": 0.002},
            {"trade_date": return_date, "factor": "style:size", "ret": 0.010},
            {"trade_date": return_date, "factor": "style:value", "ret": -0.020},
        ],
    )

    def factor_exposures_between(*, start_date, end_date, factors=None, ts_codes=None):
        calls["exposure_ts_codes"] = sorted(ts_codes or [])
        return [
            {"trade_date": exposure_date, "ts_code": "000001.SZ", "factor": "size", "value": 0.5},
            {"trade_date": exposure_date, "ts_code": "000001.SZ", "factor": "value", "value": 0.2},
            {"trade_date": exposure_date, "ts_code": "000002.SZ", "factor": "size", "value": -0.1},
            {"trade_date": exposure_date, "ts_code": "000002.SZ", "factor": "value", "value": 0.4},
        ]

    monkeypatch.setattr(pit.risk_model_repository, "factor_exposures_between", factor_exposures_between)
    def load_exposure_panel_context_between(*, start_date, end_date, ts_codes=None):
        calls["context_ts_codes"] = sorted(ts_codes or [])
        return [
            {"trade_date": exposure_date, "ts_code": "000001.SZ", "mcap": 100.0, "industry_code": "bank", "industry_name": None},
            {"trade_date": exposure_date, "ts_code": "000002.SZ", "mcap": 200.0, "industry_code": "bank", "industry_name": None},
        ]

    monkeypatch.setattr(
        pit.risk_model_repository,
        "load_exposure_panel_context_between",
        load_exposure_panel_context_between,
    )
    monkeypatch.setattr(
        pit.risk_model_repository, "load_attribution_return_panels_between",
        lambda *, previous_by_date, ts_codes=None: {
            return_date: {"as_of": return_date.isoformat(), "rows": [
                {"ts_code": "000001.SZ", "excess_ret": 0.011},
                {"ts_code": "000002.SZ", "excess_ret": -0.006},
            ]}
        },
    )
    monkeypatch.setattr(
        pit.risk_model_repository, "specific_returns_between",
        lambda *, start_date, end_date, ts_codes=None: [
            {"trade_date": return_date, "ts_code": "000001.SZ", "specific_return": 0.007},
            {"trade_date": return_date, "ts_code": "000002.SZ", "specific_return": 0.0},
        ],
    )
    monkeypatch.setattr(pit.risk_model_repository, "factor_covariance_dates", lambda *, end_date: [exposure_date])
    monkeypatch.setattr(
        pit.risk_model_repository, "factor_covariance_for_dates",
        lambda *, dates: [
            {"trade_date": exposure_date, "factor_i": factor_i, "factor_j": factor_j, "cov": 0.01 if factor_i == factor_j else 0.0}
            for factor_i in ("country", "industry:bank", "style:size", "style:value")
            for factor_j in ("country", "industry:bank", "style:size", "style:value")
        ],
    )
    monkeypatch.setattr(pit.risk_model_repository, "specific_risk_dates", lambda *, end_date: [exposure_date])
    monkeypatch.setattr(
        pit.risk_model_repository, "specific_risk_for_dates",
        lambda *, dates, ts_codes=None: [
            {"trade_date": exposure_date, "ts_code": "000001.SZ", "var": 0.001},
            {"trade_date": exposure_date, "ts_code": "000002.SZ", "var": 0.002},
        ],
    )
    # benchmark now comes from constituents_between + normalize (weights 40/60 -> 0.4/0.6)
    monkeypatch.setattr(
        pit.pit_data_repository, "constituents_between",
        lambda index_code, start_date, end_date: [
            {"ts_code": "000001.SZ", "weight": 40.0, "in_date": date(2026, 1, 1), "out_date": None},
            {"ts_code": "000002.SZ", "weight": 60.0, "in_date": date(2026, 1, 1), "out_date": None},
        ],
    )

    result = build_attribution_report(
        start_date=return_date,
        end_date=return_date,
        holdings_by_date={exposure_date: {"000001.SZ": 0.7, "000002.SZ": 0.3}},
        benchmark_index_code="000300.SH",
    )

    assert result["status"] == "ok"
    assert calls["exposure_ts_codes"] == ["000001.SZ", "000002.SZ"]  # union passed to the batched exposure read
    assert calls["context_ts_codes"] == ["000001.SZ", "000002.SZ"]
    period = result["periods"][0]
    assert period["period"] == {"return_date": "2026-06-16", "exposure_date": "2026-06-15"}
    assert period["returns"]["active"] == pytest.approx(0.0051)
    assert period["residual"]["active"] == pytest.approx(0.0, abs=1e-12)
    assert period["specific"]["active"] == pytest.approx(0.0021)
    assert result["reconciliation"]["max_abs_active_residual"] == pytest.approx(0.0, abs=1e-12)
    assert "persisted specific_returns" in result["reconciliation"]["residual_policy"]
    assert result["linked_attribution"]["linked_return"] == pytest.approx(0.0051)
    assert result["provenance"]["specific_return_source"] == "persisted specific_returns table"
    assert result["provenance"]["specific_return_gate"].startswith("verify_specific_returns")
    assert period["provenance"]["specific_return_source"] == "persisted specific_returns table"


def test_attr3b_specific_returns_compare_frozen_to_rebuilt_path(monkeypatch: pytest.MonkeyPatch) -> None:
    import src.quant.attribution.specific as specific

    target = date(2026, 6, 16)
    monkeypatch.setattr(
        specific.risk_model_repository,
        "specific_returns_for_date",
        lambda return_date: [
            {"ts_code": "000001.SZ", "specific_return": 0.001},
            {"ts_code": "000002.SZ", "specific_return": -0.002},
        ],
    )
    monkeypatch.setattr(
        specific,
        "reconstructed_specific_returns",
        lambda return_date: [
            {"ts_code": "000001.SZ", "specific_return": 0.001 + 1e-12},
            {"ts_code": "000002.SZ", "specific_return": -0.002},
        ],
    )

    result = specific.verify_specific_returns_against_risk_model([target], tolerance=1e-9)

    assert result["status"] == "ok"
    assert result["source"] == "persisted specific_returns vs rebuilt persisted-X/f/qfq excess return"
    assert result["compared_count"] == 2
    assert result["max_abs_diff"] == pytest.approx(1e-12)
    assert result["errors"] == []
