from __future__ import annotations

import pytest

from src.quant.fundamental_ttm import rebuild_ttm_flows


pytestmark = pytest.mark.unit


def test_h1_anchor_rebuilds_flow_and_depreciation_ttm_from_ytd_rows() -> None:
    result = rebuild_ttm_flows(
        {
            "2025-12-31": _period(revenue=1_000, oper_cost=600, sell_exp=80, admin_exp=40, depreciation=50, cfo=90, income=80),
            "2026-06-30": _period(revenue=650, oper_cost=390, sell_exp=45, admin_exp=25, depreciation=35, cfo=70, income=60),
            "2025-06-30": _period(revenue=500, oper_cost=300, sell_exp=35, admin_exp=20, depreciation=20, cfo=45, income=30),
        },
        anchor_period="2026-06-30",
    )

    assert result["status"] == "ok"
    assert result["source_periods"] == {
        "anchor": "2026-06-30",
        "previous_fy": "2025-12-31",
        "previous_same_period": "2025-06-30",
    }
    assert result["flows"]["revenue"]["value"] == pytest.approx(1_150)
    assert result["flows"]["oper_cost"]["value"] == pytest.approx(690)
    assert result["flows"]["sga_expense"]["value"] == pytest.approx(135)
    assert result["flows"]["depr_fa_coga_dpba"]["value"] == pytest.approx(65)
    assert result["flows"]["n_cashflow_act"]["value"] == pytest.approx(115)
    assert result["flows"]["n_income_attr_p"]["value"] == pytest.approx(110)


def test_fiscal_year_anchor_uses_current_fy_without_previous_year_requirement() -> None:
    result = rebuild_ttm_flows(
        {
            "2025-12-31": _period(revenue=1_000, oper_cost=600, sell_exp=80, admin_exp=40, depreciation=50, cfo=90, income=80),
        },
        anchor_period="2025-12-31",
    )

    assert result["status"] == "ok"
    assert result["fiscal_year_anchor"] is True
    assert result["source_periods"] == {"anchor": "2025-12-31", "previous_fy": None, "previous_same_period": None}
    assert result["flows"]["revenue"]["value"] == pytest.approx(1_000)
    assert result["flows"]["depr_fa_coga_dpba"]["value"] == pytest.approx(50)


def test_q1_anchor_can_rebuild_revenue_while_depreciation_is_insufficient() -> None:
    result = rebuild_ttm_flows(
        {
            "2025-12-31": _period(revenue=1_000, oper_cost=600, sell_exp=80, admin_exp=40, depreciation=50, cfo=90, income=80),
            "2026-03-31": _period(revenue=260, oper_cost=160, sell_exp=20, admin_exp=10, depreciation=None, cfo=25, income=18),
            "2025-03-31": _period(revenue=210, oper_cost=130, sell_exp=18, admin_exp=9, depreciation=None, cfo=20, income=12),
        },
        anchor_period="2026-03-31",
    )

    assert result["status"] == "partial"
    assert result["flows"]["revenue"]["status"] == "ok"
    assert result["flows"]["revenue"]["value"] == pytest.approx(1_050)
    assert result["flows"]["depr_fa_coga_dpba"]["status"] == "insufficient"
    assert "missing_anchor_value" in result["flows"]["depr_fa_coga_dpba"]["missing"]
    assert "missing_previous_same_value" in result["flows"]["depr_fa_coga_dpba"]["missing"]


def test_missing_previous_fy_marks_each_flow_insufficient_without_fabrication() -> None:
    result = rebuild_ttm_flows(
        {
            "2026-06-30": _period(revenue=650, oper_cost=390, sell_exp=45, admin_exp=25, depreciation=35, cfo=70, income=60),
            "2025-06-30": _period(revenue=500, oper_cost=300, sell_exp=35, admin_exp=20, depreciation=20, cfo=45, income=30),
        },
        anchor_period="2026-06-30",
    )

    assert result["status"] == "partial"
    assert result["flows"]["revenue"]["value"] is None
    assert result["flows"]["revenue"]["status"] == "insufficient"
    assert "missing_previous_fy_period" in result["flows"]["revenue"]["missing"]


def test_missing_same_period_prior_year_marks_each_flow_insufficient_without_fabrication() -> None:
    result = rebuild_ttm_flows(
        {
            "2025-12-31": _period(revenue=1_000, oper_cost=600, sell_exp=80, admin_exp=40, depreciation=50, cfo=90, income=80),
            "2026-06-30": _period(revenue=650, oper_cost=390, sell_exp=45, admin_exp=25, depreciation=35, cfo=70, income=60),
        },
        anchor_period="2026-06-30",
    )

    assert result["flows"]["revenue"]["value"] is None
    assert result["flows"]["revenue"]["status"] == "insufficient"
    assert "missing_previous_same_period" in result["flows"]["revenue"]["missing"]


def test_cross_year_uses_calendar_previous_year_same_period_not_nearest_row() -> None:
    result = rebuild_ttm_flows(
        {
            "2024-12-31": _period(revenue=900, oper_cost=540, sell_exp=70, admin_exp=35, depreciation=45, cfo=80, income=70),
            "2025-03-31": _period(revenue=260, oper_cost=150, sell_exp=22, admin_exp=11, depreciation=12, cfo=30, income=20),
            "2024-03-31": _period(revenue=200, oper_cost=120, sell_exp=17, admin_exp=8, depreciation=10, cfo=22, income=15),
            "2024-09-30": _period(revenue=700, oper_cost=430, sell_exp=55, admin_exp=28, depreciation=35, cfo=60, income=50),
        },
        anchor_period="2025-03-31",
    )

    assert result["source_periods"]["previous_same_period"] == "2024-03-31"
    assert result["flows"]["revenue"]["value"] == pytest.approx(960)
    assert result["flows"]["n_income_attr_p"]["value"] == pytest.approx(75)


def _period(
    *,
    revenue: float,
    oper_cost: float,
    sell_exp: float,
    admin_exp: float,
    depreciation: float | None,
    cfo: float,
    income: float,
) -> dict[str, object]:
    row: dict[str, object] = {
        "total_revenue": revenue,
        "oper_cost": oper_cost,
        "sell_exp": sell_exp,
        "admin_exp": admin_exp,
        "n_cashflow_act": cfo,
        "free_cashflow": cfo * 0.75,
        "n_income_attr_p": income,
        "operate_profit": income + 20,
    }
    if depreciation is not None:
        row["depr_fa_coga_dpba"] = depreciation
    return row
