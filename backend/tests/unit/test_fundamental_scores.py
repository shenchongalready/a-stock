import pytest

from src.config import fund_score_config
from src.quant.fundamental_scores import altman_z_score, beneish_m_score, piotroski_f_score


pytestmark = pytest.mark.unit


def test_piotroski_f_score_full_components_score_nine() -> None:
    curr = {
        "n_income_attr_p": 120.0,
        "total_assets": 1_000.0,
        "n_cashflow_act": 160.0,
        "long_term_debt": 120.0,
        "current_ratio": 1.8,
        "total_share": 100.0,
        "grossprofit_margin": 0.42,
        "total_revenue": 900.0,
    }
    prev = {
        "n_income_attr_p": 80.0,
        "total_assets": 1_000.0,
        "n_cashflow_act": 70.0,
        "long_term_debt": 180.0,
        "current_ratio": 1.3,
        "total_share": 100.0,
        "grossprofit_margin": 0.35,
        "total_revenue": 750.0,
    }

    result = piotroski_f_score(curr, prev)

    assert result["source"] == "academic:Piotroski 2000"
    assert result["score"] == 9
    assert result["available_components"] == 9
    assert result["missing"] == []
    assert all(component["score"] == 1 for component in result["components"].values())


def test_piotroski_f_score_component_failures_do_not_count() -> None:
    curr = {
        "n_income_attr_p": -20.0,
        "total_assets": 1_000.0,
        "n_cashflow_act": -30.0,
        "long_term_debt": 200.0,
        "current_ratio": 1.0,
        "total_share": 120.0,
        "grossprofit_margin": 0.30,
        "total_revenue": 700.0,
    }
    prev = {
        "n_income_attr_p": 40.0,
        "total_assets": 1_000.0,
        "n_cashflow_act": 50.0,
        "long_term_debt": 100.0,
        "current_ratio": 1.5,
        "total_share": 100.0,
        "grossprofit_margin": 0.40,
        "total_revenue": 800.0,
    }

    result = piotroski_f_score(curr, prev)

    assert result["score"] == 0
    assert result["available_components"] == 9
    assert result["missing"] == []
    assert all(component["score"] == 0 for component in result["components"].values())


def test_piotroski_f_score_missing_components_are_transparent() -> None:
    curr = {"n_income_attr_p": 120.0, "total_assets": 1_000.0, "n_cashflow_act": 140.0}

    result = piotroski_f_score(curr, prev={})

    assert result["score"] == 3
    assert result["available_components"] == 3
    assert "delta_roa_positive" in result["missing"]
    assert "delta_current_ratio_up" in result["missing"]
    assert result["components"]["roa_positive"]["score"] == 1
    assert result["components"]["cfo_positive"]["score"] == 1
    assert result["components"]["cfo_gt_net_income"]["score"] == 1


def test_altman_z_score_safe_grey_and_distress_zones() -> None:
    safe = altman_z_score(
        {
            "working_capital": 300.0,
            "retained_earnings": 250.0,
            "ebit": 180.0,
            "total_assets": 1_000.0,
            "book_equity": 700.0,
            "total_liab": 300.0,
        }
    )
    grey = altman_z_score(
        {
            "working_capital": 40.0,
            "retained_earnings": 100.0,
            "ebit": 80.0,
            "total_assets": 1_000.0,
            "book_equity": 400.0,
            "total_liab": 600.0,
        }
    )
    distress = altman_z_score(
        {
            "working_capital": -100.0,
            "retained_earnings": 20.0,
            "ebit": 10.0,
            "total_assets": 1_000.0,
            "book_equity": 100.0,
            "total_liab": 900.0,
        }
    )

    assert safe["source"] == "academic:Altman Z'' emerging-market variant"
    assert safe["z"] == pytest.approx(6.4426)
    assert safe["zone"] == "safe"
    assert grey["z"] == pytest.approx(1.826)
    assert grey["zone"] == "grey"
    assert distress["z"] == pytest.approx(-0.4069333333)
    assert distress["zone"] == "distress"


def test_altman_z_score_threshold_boundaries() -> None:
    at_safe_boundary = altman_z_score(
        {"working_capital": 0, "retained_earnings": 0, "ebit": 0, "total_assets": 1_000, "book_equity": 2_600, "total_liab": 1_050}
    )
    at_grey_boundary = altman_z_score(
        {"working_capital": 0, "retained_earnings": 0, "ebit": 0, "total_assets": 1_000, "book_equity": 1_100, "total_liab": 1_050}
    )

    assert at_safe_boundary["z"] == pytest.approx(2.6)
    assert at_safe_boundary["zone"] == "grey"
    assert at_grey_boundary["z"] == pytest.approx(1.1)
    assert at_grey_boundary["zone"] == "grey"


def test_altman_z_score_uses_approved_statement_columns() -> None:
    result = altman_z_score(
        {
            "total_cur_assets": 390.0,
            "total_cur_liab": 220.0,
            "undistr_porfit": 160.0,
            "surplus_rese": 20.0,
            "operate_profit": 140.0,
            "total_assets": 1150.0,
            "total_hldr_eqy_inc_min_int": 500.0,
            "total_liab": 650.0,
        }
    )

    assert result["z"] == pytest.approx(3.1057792642)
    assert result["zone"] == "safe"
    assert result["missing"] == []


def test_altman_z_score_missing_data_does_not_invent_zone() -> None:
    result = altman_z_score({"working_capital": 100, "total_assets": 1_000})

    assert result["z"] is None
    assert result["zone"] is None
    assert set(result["missing"]) == {
        "x2_retained_earnings_to_assets",
        "x3_ebit_to_assets",
        "x4_book_equity_to_liabilities",
    }


def test_beneish_m_score_exposes_unvalidated_reference_lines() -> None:
    prev = {
        "accounts_receiv": 100,
        "total_revenue": 1000,
        "oper_cost": 600,
        "total_assets": 1000,
        "total_cur_assets": 400,
        "fix_assets": 500,
        "depreciation": 50,
        "sell_exp": 80,
        "admin_exp": 40,
        "total_liab": 400,
        "n_income_attr_p": 80,
        "n_cashflow_act": 90,
    }
    normal = {
        "accounts_receiv": 105,
        "total_revenue": 1050,
        "oper_cost": 620,
        "total_assets": 1100,
        "total_cur_assets": 450,
        "fix_assets": 520,
        "depreciation": 55,
        "sell_exp": 82,
        "admin_exp": 43,
        "total_liab": 420,
        "n_income_attr_p": 85,
        "n_cashflow_act": 100,
    }
    suspicious = {
        "accounts_receiv": 220,
        "total_revenue": 1150,
        "oper_cost": 760,
        "total_assets": 1150,
        "total_cur_assets": 390,
        "fix_assets": 430,
        "depreciation": 25,
        "sell_exp": 70,
        "admin_exp": 35,
        "total_liab": 650,
        "n_income_attr_p": 180,
        "n_cashflow_act": 20,
    }

    normal_result = beneish_m_score(normal, prev)
    suspicious_result = beneish_m_score(suspicious, prev)

    assert normal_result["source"] == "academic:Beneish 1999"
    assert normal_result["m"] == pytest.approx(-2.4275028334)
    assert normal_result["flag"] is False
    assert normal_result["flag_basis"] == "beneish_1999_us_reference_line"
    assert normal_result["flag_validated_for_a_share"] is False
    assert normal_result["flag_confidence"] == "low"
    assert normal_result["threshold_references"][0]["threshold"] == -2.22
    assert normal_result["threshold_references"][0]["exceeded"] is False
    assert normal_result["threshold_references"][0]["validated_for_a_share"] is False
    assert normal_result["status"] == "ok"
    assert suspicious_result["m"] == pytest.approx(-0.0237971724)
    assert suspicious_result["flag"] is True
    assert suspicious_result["flag_interpretation"] == "reference_line_not_manipulation_label"
    assert suspicious_result["threshold_references"][0]["exceeded"] is True
    assert suspicious_result["threshold_references"][1]["exceeded"] is True
    assert suspicious_result["status"] == "ok"


def test_beneish_m_score_requires_oper_cost_for_gmi() -> None:
    result = beneish_m_score(
        curr={
            "accounts_receiv": 105,
            "total_revenue": 1050,
            "grossprofit_margin": 0.41,
            "total_assets": 1100,
            "total_cur_assets": 450,
            "fix_assets": 520,
            "depr_fa_coga_dpba": 55,
            "sell_exp": 82,
            "admin_exp": 43,
            "total_liab": 420,
            "n_income_attr_p": 85,
            "n_cashflow_act": 100,
        },
        prev={
            "accounts_receiv": 100,
            "total_revenue": 1000,
            "grossprofit_margin": 0.40,
            "total_assets": 1000,
            "total_cur_assets": 400,
            "fix_assets": 500,
            "depr_fa_coga_dpba": 50,
            "sell_exp": 80,
            "admin_exp": 40,
            "total_liab": 400,
            "n_income_attr_p": 80,
            "n_cashflow_act": 90,
        },
    )

    assert result["status"] == "insufficient_data"
    assert result["m"] is None
    assert "gmi" in result["missing"]


def test_beneish_m_score_treats_near_zero_denominator_as_insufficient() -> None:
    result = beneish_m_score(
        curr=_beneish_row(total_revenue=1_000.0),
        prev=_beneish_row(total_revenue=0.0),
    )

    assert result["status"] == "insufficient_data"
    assert result["m"] is None
    assert {"dsri", "sgi", "sgai"} <= set(result["missing"])


def test_beneish_m_score_clamps_extreme_index_components() -> None:
    curr = _beneish_row(total_revenue=1_000.0, accounts_receiv=10_000.0)
    prev = _beneish_row(total_revenue=1_000.0, accounts_receiv=1.0)

    result = beneish_m_score(curr, prev)

    assert result["status"] == "ok"
    assert result["components"]["dsri"] == pytest.approx(fund_score_config.FUND_SCORE_BENEISH_INDEX_MAX)
    assert result["m"] < 100


def test_beneish_m_score_rejects_non_positive_current_revenue() -> None:
    result = beneish_m_score(
        curr=_beneish_row(total_revenue=-10.0),
        prev=_beneish_row(total_revenue=1_000.0),
    )

    assert result["status"] == "insufficient_data"
    assert result["m"] is None
    assert {"dsri", "gmi", "sgi", "sgai"} <= set(result["missing"])


def _beneish_row(
    *,
    total_revenue: float = 1_000.0,
    accounts_receiv: float = 100.0,
    oper_cost: float = 600.0,
    depreciation: float = 50.0,
    n_income_attr_p: float = 80.0,
    n_cashflow_act: float = 90.0,
) -> dict[str, float]:
    return {
        "accounts_receiv": accounts_receiv,
        "total_revenue": total_revenue,
        "oper_cost": oper_cost,
        "total_assets": 1_000.0,
        "total_cur_assets": 400.0,
        "fix_assets": 500.0,
        "depreciation": depreciation,
        "sell_exp": 80.0,
        "admin_exp": 40.0,
        "total_liab": 400.0,
        "n_income_attr_p": n_income_attr_p,
        "n_cashflow_act": n_cashflow_act,
    }


def test_beneish_m_score_insufficient_data_does_not_invent_m_score() -> None:
    result = beneish_m_score(
        curr={"accounts_receiv": 100, "total_revenue": 1000, "total_assets": 1000},
        prev={"accounts_receiv": 90, "total_revenue": 900, "total_assets": 900},
    )

    assert result["m"] is None
    assert result["flag"] is None
    assert result["status"] == "insufficient_data"
    assert "gmi" in result["missing"]
    assert "depi" in result["missing"]
    assert "tata" in result["missing"]
