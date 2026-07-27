from __future__ import annotations

from copy import deepcopy
from datetime import date

import pytest

from src.config import fund_score_config
from src.services.factor import factor_service
from src.services.fundamental.fundamental_score_service import (
    compute_academic_fundamental_scores,
    compute_academic_fundamental_scores_from_rows,
)


pytestmark = pytest.mark.unit


def _academic_rows() -> dict[str, list[dict[str, object]]]:
    return {
        "financial_indicators": [
            {
                "ts_code": "000001.SZ",
                "end_date": "2024-12-31",
                "ann_date": "2025-03-30",
                "roe": 9.0,
                "grossprofit_margin": 42.0,
                "current_ratio": 1.7,
                "quick_ratio": 1.2,
            },
            {
                "ts_code": "000001.SZ",
                "end_date": "2023-12-31",
                "ann_date": "2024-03-30",
                "roe": 6.0,
                "grossprofit_margin": 38.0,
                "current_ratio": 1.4,
                "quick_ratio": 1.0,
            },
        ],
        "income_statements": [
            {
                "ts_code": "000001.SZ",
                "end_date": "2024-12-31",
                "ann_date": "2025-03-30",
                "total_revenue": 1150.0,
                "oper_cost": 760.0,
                "operate_profit": 140.0,
                "n_income_attr_p": 120.0,
                "sell_exp": 70.0,
                "admin_exp": 35.0,
            },
            {
                "ts_code": "000001.SZ",
                "end_date": "2023-12-31",
                "ann_date": "2024-03-30",
                "total_revenue": 1000.0,
                "oper_cost": 600.0,
                "operate_profit": 95.0,
                "n_income_attr_p": 80.0,
                "sell_exp": 80.0,
                "admin_exp": 40.0,
            },
        ],
        "balance_sheets": [
            {
                "ts_code": "000001.SZ",
                "end_date": "2024-12-31",
                "ann_date": "2025-03-30",
                "total_assets": 1150.0,
                "total_liab": 650.0,
                "total_hldr_eqy_inc_min_int": 500.0,
                "undistr_porfit": 160.0,
                "surplus_rese": 20.0,
                "total_cur_assets": 390.0,
                "total_cur_liab": 220.0,
                "fix_assets": 430.0,
                "accounts_receiv": 220.0,
                "long_term_debt": 180.0,
                "total_share": 100.0,
            },
            {
                "ts_code": "000001.SZ",
                "end_date": "2023-12-31",
                "ann_date": "2024-03-30",
                "total_assets": 1000.0,
                "total_liab": 400.0,
                "total_hldr_eqy_inc_min_int": 600.0,
                "undistr_porfit": 100.0,
                "surplus_rese": 20.0,
                "total_cur_assets": 400.0,
                "total_cur_liab": 280.0,
                "fix_assets": 500.0,
                "accounts_receiv": 100.0,
                "long_term_debt": 200.0,
                "total_share": 100.0,
            },
        ],
        "cashflow_statements": [
            {
                "ts_code": "000001.SZ",
                "end_date": "2024-12-31",
                "ann_date": "2025-03-30",
                "n_cashflow_act": 20.0,
                "free_cashflow": 12.0,
                "depr_fa_coga_dpba": 25.0,
            },
            {
                "ts_code": "000001.SZ",
                "end_date": "2023-12-31",
                "ann_date": "2024-03-30",
                "n_cashflow_act": 90.0,
                "free_cashflow": 70.0,
                "depr_fa_coga_dpba": 50.0,
            },
        ],
    }


class _FakeFundamentalStore:
    def __init__(self, rows: dict[str, list[dict[str, object]]]) -> None:
        self.rows = rows
        self.calls: list[tuple[str, dict[str, object]]] = []

    def list_financial_indicators(self, **kwargs: object) -> list[dict[str, object]]:
        self.calls.append(("financial_indicators", kwargs))
        return self.rows["financial_indicators"]

    def list_income_statements(self, **kwargs: object) -> list[dict[str, object]]:
        self.calls.append(("income_statements", kwargs))
        return self.rows["income_statements"]

    def list_balance_sheets(self, **kwargs: object) -> list[dict[str, object]]:
        self.calls.append(("balance_sheets", kwargs))
        return self.rows["balance_sheets"]

    def list_cashflow_statements(self, **kwargs: object) -> list[dict[str, object]]:
        self.calls.append(("cashflow_statements", kwargs))
        return self.rows["cashflow_statements"]


def test_academic_fundamental_scores_use_pit_store_as_of_date() -> None:
    as_of = date(2025, 4, 30)
    fake_store = _FakeFundamentalStore(_academic_rows())

    result = compute_academic_fundamental_scores("000001.SZ", as_of_date=as_of, store=fake_store)  # type: ignore[arg-type]

    assert {name for name, _ in fake_store.calls} == {
        "financial_indicators",
        "income_statements",
        "balance_sheets",
        "cashflow_statements",
    }
    assert all(call["as_of_date"] == as_of for _, call in fake_store.calls)
    assert all(call["ts_code"] == "000001.SZ" for _, call in fake_store.calls)
    assert result["as_of_date"] == "2025-04-30"
    assert result["current_period"] == "2024-12-31"
    assert result["factor_score"] is not None
    assert result["scores"]["piotroski_f_score"]["source"] == "academic:Piotroski 2000"
    assert result["scores"]["altman_z_score"]["source"] == "academic:Altman Z'' emerging-market variant"
    assert result["scores"]["beneish_m_score"]["source"] == "academic:Beneish 1999"
    assert {signal["key"] for signal in result["risk_signals"]} == {"altman_distress", "beneish_accounting_risk"}


def test_beneish_risk_signal_is_low_confidence_cautionary_not_manipulation_label() -> None:
    result = compute_academic_fundamental_scores_from_rows(
        ts_code="000001.SZ",
        as_of_date="2025-04-30",
        **_academic_rows(),
    )

    signal = next(item for item in result["risk_signals"] if item["key"] == "beneish_accounting_risk")
    beneish = result["scores"]["beneish_m_score"]
    assert beneish["flag"] is True
    assert signal["active"] is None
    assert signal["severity"] == "LOW"
    assert signal["confidence"] == "low"
    assert signal["signal_type"] == "continuous_accounting_risk_diagnostic"
    assert signal["evidence"]["m"] == beneish["m"]
    assert signal["evidence"]["validation"] == {
        "validated_for_a_share": False,
        "confidence": "low",
        "audit_path": (
            "resources/governance/"
            "beneish-ashare-validation-20260623140953.md"
        ),
        "interpretation": "continuous_cautionary_signal_not_manipulation_label",
    }
    assert signal["evidence"]["threshold_references"][0]["interpretation"] == "reference_line_not_manipulation_label"


def test_academic_fundamental_scores_keep_missing_transparent() -> None:
    result = compute_academic_fundamental_scores_from_rows(
        ts_code="000001.SZ",
        as_of_date="2025-04-30",
        financial_indicators=[{"ts_code": "000001.SZ", "end_date": "2024-12-31", "ann_date": "2025-03-30"}],
        income_statements=[],
        balance_sheets=[],
        cashflow_statements=[],
    )

    assert result["factor_score"] is None
    assert result["confidence"] == 0
    assert result["scores"]["piotroski_f_score"]["available_components"] == 0
    assert result["scores"]["piotroski_f_score"]["missing"]
    assert result["scores"]["altman_z_score"]["z"] is None
    assert result["scores"]["altman_z_score"]["zone"] is None
    assert result["scores"]["altman_z_score"]["missing"]
    assert result["scores"]["beneish_m_score"]["status"] == "insufficient_data"
    assert result["scores"]["beneish_m_score"]["m"] is None
    assert result["scores"]["beneish_m_score"]["flag"] is None
    assert result["scores"]["beneish_m_score"]["missing"]
    assert result["risk_signals"][0]["active"] is None
    assert result["risk_signals"][1]["active"] is None


def test_beneish_period_guard_allows_same_period_yoy_pair() -> None:
    rows = _academic_rows()

    result = compute_academic_fundamental_scores_from_rows(
        ts_code="000001.SZ",
        as_of_date="2025-04-30",
        **rows,
    )

    assert result["current_period"] == "2024-12-31"
    assert result["previous_period"] == "2023-12-31"
    assert result["scores"]["beneish_m_score"]["status"] == "ok"
    assert result["scores"]["piotroski_f_score"]["available_components"] > 0


def test_beneish_period_guard_rejects_mismatched_prior_period() -> None:
    rows = _rows_with_periods(["2025-12-31", "2025-06-30"])

    result = compute_academic_fundamental_scores_from_rows(
        ts_code="000001.SZ",
        as_of_date="2026-04-30",
        **rows,
    )

    assert result["current_period"] == "2025-12-31"
    assert result["previous_period"] is None
    assert result["scores"]["altman_z_score"]["z"] is not None
    assert result["scores"]["beneish_m_score"]["status"] == "insufficient_data"
    assert result["scores"]["beneish_m_score"]["missing"] == ["missing_same_period_previous_year:2025-12-31"]
    assert result["scores"]["piotroski_f_score"]["status"] == "partial"
    assert result["scores"]["piotroski_f_score"]["available_components"] > 0


def test_beneish_period_guard_rejects_missing_prior_year_period() -> None:
    rows = _rows_with_periods(["2025-12-31"])

    result = compute_academic_fundamental_scores_from_rows(
        ts_code="000001.SZ",
        as_of_date="2026-04-30",
        **rows,
    )

    assert result["current_period"] == "2025-12-31"
    assert result["previous_period"] is None
    assert result["scores"]["beneish_m_score"]["status"] == "insufficient_data"
    assert result["scores"]["piotroski_f_score"]["status"] == "partial"


def test_ttm_period_basis_builds_effective_rows_for_beneish_and_piotroski(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fund_score_config, "FUND_SCORE_PERIOD_BASIS", "ttm")
    rows = _ttm_rows()

    result = compute_academic_fundamental_scores_from_rows(
        ts_code="000001.SZ",
        as_of_date="2026-09-01",
        **rows,
    )

    beneish = result["scores"]["beneish_m_score"]
    piotroski = result["scores"]["piotroski_f_score"]
    assert result["period_basis"] == "ttm"
    assert result["current_period"] == "2026-06-30"
    assert result["previous_period"] == "2025-06-30"
    assert result["ttm_flows"]["current"]["flows"]["revenue"]["value"] == pytest.approx(1_150)
    assert result["ttm_flows"]["previous"]["flows"]["revenue"]["value"] == pytest.approx(980)
    assert beneish["status"] == "ok"
    assert set(beneish["components"]) == {"dsri", "gmi", "aqi", "sgi", "depi", "sgai", "lvgi", "tata"}
    assert beneish["components"]["sgi"] == pytest.approx(1_150 / 980)
    assert beneish["components"]["dsri"] == pytest.approx((230 / 1_150) / (120 / 980))
    assert piotroski["available_components"] == 9
    assert piotroski["missing"] == []


def test_ttm_period_basis_missing_previous_anchor_is_insufficient(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fund_score_config, "FUND_SCORE_PERIOD_BASIS", "ttm")
    rows = _ttm_rows()
    rows["income_statements"] = [row for row in rows["income_statements"] if row["end_date"] != "2024-12-31"]
    rows["balance_sheets"] = [row for row in rows["balance_sheets"] if row["end_date"] != "2024-12-31"]
    rows["cashflow_statements"] = [row for row in rows["cashflow_statements"] if row["end_date"] != "2024-12-31"]

    result = compute_academic_fundamental_scores_from_rows(
        ts_code="000001.SZ",
        as_of_date="2026-09-01",
        **rows,
    )

    assert result["period_basis"] == "ttm"
    assert result["current_period"] == "2026-06-30"
    assert result["previous_period"] == "2025-06-30"
    assert result["scores"]["beneish_m_score"]["status"] == "insufficient_data"
    assert result["scores"]["piotroski_f_score"]["status"] == "partial"


def test_legacy_period_config_cannot_disable_canonical_ttm(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fund_score_config, "FUND_SCORE_PERIOD_BASIS", "same_type_yoy")

    result = compute_academic_fundamental_scores_from_rows(
        ts_code="000001.SZ",
        as_of_date="2026-09-01",
        **_ttm_rows(),
    )

    assert result["period_basis"] == "ttm"
    assert result["ttm_flows"]
    assert result["current_period"] == "2026-06-30"
    assert result["previous_period"] == "2025-06-30"


def test_factor_snapshot_exposes_academic_fundamental_additive_signal(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = _academic_rows()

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
            "financial": rows["financial_indicators"][0],
            "incomes": rows["income_statements"],
            "balances": rows["balance_sheets"],
            "cashflows": rows["cashflow_statements"],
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

    factor_by_key = {item["key"]: item for item in snapshot["factors"]}
    assert "academic_fundamental" not in factor_by_key
    assert snapshot["academic_fundamental_scores"]["factor_score"] is not None
    assert snapshot["academic_fundamental_scores"]["sources"] == [
        "academic:Piotroski 2000",
        "academic:Altman Z'' emerging-market variant",
        "academic:Beneish 1999",
    ]
    assert snapshot["summary"]["risk_signals"] == snapshot["risk_signals"]
    assert not any(
        row["factor_name"] == "academic_fundamental"
        for row in factor_service.build_factor_snapshot_rows(snapshot)
    )


def _rows_with_periods(periods: list[str]) -> dict[str, list[dict[str, object]]]:
    rows = deepcopy(_academic_rows())
    for values in rows.values():
        del values[len(periods) :]
        for idx, period in enumerate(periods):
            values[idx]["end_date"] = period
            values[idx]["ann_date"] = f"{int(period[:4]) + 1}-03-30" if period.endswith("12-31") else f"{period[:4]}-08-30"
    return rows


def _ttm_rows() -> dict[str, list[dict[str, object]]]:
    return {
        "financial_indicators": [],
        "income_statements": [
            _income("2026-06-30", revenue=650, oper_cost=390, sell=45, admin=25, income=60),
            _income("2025-12-31", revenue=1_000, oper_cost=600, sell=80, admin=40, income=80),
            _income("2025-06-30", revenue=500, oper_cost=300, sell=35, admin=20, income=30),
            _income("2024-12-31", revenue=900, oper_cost=540, sell=70, admin=35, income=70),
            _income("2024-06-30", revenue=420, oper_cost=250, sell=30, admin=15, income=25),
        ],
        "balance_sheets": [
            _balance("2026-06-30", assets=1_200, liab=650, current_assets=450, current_liab=240, fix_assets=520, receivables=230, debt=170, shares=100),
            _balance("2025-12-31", assets=1_100, liab=620, current_assets=430, current_liab=250, fix_assets=510, receivables=180, debt=180, shares=100),
            _balance("2025-06-30", assets=1_050, liab=500, current_assets=420, current_liab=260, fix_assets=500, receivables=120, debt=190, shares=100),
            _balance("2024-12-31", assets=1_000, liab=460, current_assets=400, current_liab=270, fix_assets=490, receivables=115, debt=210, shares=100),
            _balance("2024-06-30", assets=980, liab=440, current_assets=390, current_liab=280, fix_assets=480, receivables=100, debt=220, shares=100),
        ],
        "cashflow_statements": [
            _cashflow("2026-06-30", cfo=70, depreciation=35),
            _cashflow("2025-12-31", cfo=90, depreciation=50),
            _cashflow("2025-06-30", cfo=45, depreciation=20),
            _cashflow("2024-12-31", cfo=85, depreciation=45),
            _cashflow("2024-06-30", cfo=40, depreciation=18),
        ],
    }


def _income(period: str, *, revenue: float, oper_cost: float, sell: float, admin: float, income: float) -> dict[str, object]:
    return {
        "ts_code": "000001.SZ",
        "end_date": period,
        "ann_date": _ann_date(period),
        "total_revenue": revenue,
        "oper_cost": oper_cost,
        "sell_exp": sell,
        "admin_exp": admin,
        "operate_profit": income + 20,
        "n_income_attr_p": income,
    }


def _balance(
    period: str,
    *,
    assets: float,
    liab: float,
    current_assets: float,
    current_liab: float,
    fix_assets: float,
    receivables: float,
    debt: float,
    shares: float,
) -> dict[str, object]:
    return {
        "ts_code": "000001.SZ",
        "end_date": period,
        "ann_date": _ann_date(period),
        "total_assets": assets,
        "total_liab": liab,
        "total_hldr_eqy_inc_min_int": assets - liab,
        "undistr_porfit": 100.0,
        "surplus_rese": 20.0,
        "total_cur_assets": current_assets,
        "total_cur_liab": current_liab,
        "fix_assets": fix_assets,
        "accounts_receiv": receivables,
        "long_term_debt": debt,
        "total_share": shares,
    }


def _cashflow(period: str, *, cfo: float, depreciation: float) -> dict[str, object]:
    return {
        "ts_code": "000001.SZ",
        "end_date": period,
        "ann_date": _ann_date(period),
        "n_cashflow_act": cfo,
        "depr_fa_coga_dpba": depreciation,
    }


def _ann_date(period: str) -> str:
    year = int(period[:4])
    if period.endswith("12-31"):
        return f"{year + 1}-03-30"
    if period.endswith("06-30"):
        return f"{year}-08-30"
    return f"{year}-10-30"
