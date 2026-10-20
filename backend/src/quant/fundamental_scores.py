"""Grounded academic fundamental scoring formulas.

The pure functions in this module do not read databases or environment state.
PIT/as-of data loading is handled by services that call these functions.
"""

from __future__ import annotations

from typing import Any

from src.config import fund_score_config as fund_score_cfg
from src.utils.coercion import to_float_tv as _to_float


PIOTROSKI_SOURCE = "academic:Piotroski 2000"
ALTMAN_SOURCE = "academic:Altman Z'' emerging-market variant"
BENEISH_SOURCE = "academic:Beneish 1999"


def piotroski_f_score(curr: dict[str, Any], prev: dict[str, Any] | None) -> dict[str, Any]:
    """Compute Piotroski (2000) F-Score, a 9-item 0-9 accounting quality score.

    Components follow Piotroski (2000): profitability (ROA, CFO, delta ROA,
    accrual quality), leverage/liquidity/source of funds (delta leverage,
    delta current ratio, no new shares), and operating efficiency (delta gross
    margin, delta asset turnover). Missing components are not scored and are
    reported transparently.
    """

    previous = prev or {}
    components = {
        "roa_positive": _component(_roa(curr), 0, op="gt", missing=["net_income", "total_assets"]),
        "cfo_positive": _component(_cashflow_from_operations(curr), 0, op="gt", missing=["operating_cash_flow"]),
        "delta_roa_positive": _component_delta(_roa(curr), _roa(previous), op="gt", missing=["current_roa", "previous_roa"]),
        "cfo_gt_net_income": _component_compare(
            _cashflow_from_operations(curr),
            _net_income(curr),
            op="gt",
            missing=["operating_cash_flow", "net_income"],
        ),
        "delta_leverage_down": _component_delta(
            _long_term_debt_ratio(curr),
            _long_term_debt_ratio(previous),
            op="lt",
            missing=["current_long_term_debt_ratio", "previous_long_term_debt_ratio"],
        ),
        "delta_current_ratio_up": _component_delta(
            _current_ratio(curr),
            _current_ratio(previous),
            op="gt",
            missing=["current_current_ratio", "previous_current_ratio"],
        ),
        "no_new_shares": _component_delta(
            _shares_outstanding(curr),
            _shares_outstanding(previous),
            op="le",
            missing=["current_shares_outstanding", "previous_shares_outstanding"],
        ),
        "delta_gross_margin_up": _component_delta(
            _gross_margin(curr),
            _gross_margin(previous),
            op="gt",
            missing=["current_gross_margin", "previous_gross_margin"],
        ),
        "delta_asset_turnover_up": _component_delta(
            _asset_turnover(curr),
            _asset_turnover(previous),
            op="gt",
            missing=["current_asset_turnover", "previous_asset_turnover"],
        ),
    }
    missing = [name for name, item in components.items() if item["missing"]]
    score = sum(int(item["score"]) for item in components.values())
    available = sum(1 for item in components.values() if not item["missing"])
    return {
        "score": score if available else None,
        "max_score": 9,
        "available_components": available,
        "status": "ok" if available == 9 else "partial" if available else "insufficient_data",
        "components": components,
        "missing": missing,
        "source": PIOTROSKI_SOURCE,
    }


def altman_z_score(fin: dict[str, Any]) -> dict[str, Any]:
    """Compute Altman Z'' bankruptcy-risk score.

    This uses the Altman Z'' private/emerging-market variant:
    ``Z'' = 6.56*X1 + 3.26*X2 + 6.72*X3 + 1.05*X4``, where
    X1=working capital / total assets, X2=retained earnings / total assets,
    X3=EBIT / total assets, X4=book equity / total liabilities. Published
    Z'' thresholds classify >2.6 as safe, 1.1-2.6 as grey zone, and <1.1 as
    distress. It deliberately avoids the original public-manufacturer market
    value term, which is less stable for A-share accounting use.
    """

    total_assets = _total_assets(fin)
    total_liabilities = _total_liabilities(fin)
    components = {
        "x1_working_capital_to_assets": _ratio(_working_capital(fin), total_assets),
        "x2_retained_earnings_to_assets": _ratio(_retained_earnings(fin), total_assets),
        "x3_ebit_to_assets": _ratio(_ebit(fin), total_assets),
        "x4_book_equity_to_liabilities": _ratio(_book_equity(fin), total_liabilities),
    }
    missing = [name for name, value in components.items() if value is None]
    if missing:
        return {
            "z": None,
            "zone": None,
            "status": "insufficient_data",
            "available_components": 4 - len(missing),
            "max_components": 4,
            "components": components,
            "missing": missing,
            "source": ALTMAN_SOURCE,
        }

    z_value = (
        6.56 * components["x1_working_capital_to_assets"]
        + 3.26 * components["x2_retained_earnings_to_assets"]
        + 6.72 * components["x3_ebit_to_assets"]
        + 1.05 * components["x4_book_equity_to_liabilities"]
    )
    if z_value > 2.6:
        zone = "safe"
    elif z_value >= 1.1:
        zone = "grey"
    else:
        zone = "distress"
    return {
        "z": z_value,
        "zone": zone,
        "status": "ok",
        "available_components": 4,
        "max_components": 4,
        "components": components,
        "missing": [],
        "source": ALTMAN_SOURCE,
    }


def beneish_m_score(curr: dict[str, Any], prev: dict[str, Any] | None) -> dict[str, Any]:
    """Compute Beneish (1999) 8-variable M-Score.

    Formula: ``M = -4.84 + 0.92*DSRI + 0.528*GMI + 0.404*AQI + 0.892*SGI
    + 0.115*DEPI - 0.172*SGAI + 4.679*TATA - 0.327*LVGI``. Beneish
    (1999) reports a US-sample reference threshold at ``M > -2.22``. The
    A-share validation audit did not find positive fraud-proxy lift for this
    binary line, so the threshold is exposed only as a low-confidence reference
    marker and must not be rendered as a confirmed manipulation label. Missing
    variables make the whole score insufficient_data; no default values are used
    to manufacture an M-Score.
    """

    previous = prev or {}
    components = {
        "dsri": _beneish_index(_receivables_ratio(curr), _receivables_ratio(previous)),
        "gmi": _beneish_index(_beneish_gross_margin(previous), _beneish_gross_margin(curr)),
        "aqi": _beneish_index(_asset_quality_index_base(curr), _asset_quality_index_base(previous)),
        "sgi": _beneish_index(_positive_revenue(curr), _positive_revenue(previous)),
        "depi": _beneish_index(_depreciation_rate(previous), _depreciation_rate(curr)),
        "sgai": _beneish_index(_sga_ratio(curr), _sga_ratio(previous)),
        "lvgi": _beneish_index(_leverage_ratio(curr), _leverage_ratio(previous)),
        "tata": _beneish_tata(curr),
    }
    missing = [name for name, value in components.items() if value is None]
    if missing:
        return {
            "m": None,
            "flag": None,
            "status": "insufficient_data",
            "available_components": 8 - len(missing),
            "max_components": 8,
            "components": components,
            "missing": missing,
            "source": BENEISH_SOURCE,
        }

    # Coefficients and threshold are the grounded Beneish (1999) 8-variable model.
    m_value = (
        -4.84
        + 0.92 * components["dsri"]
        + 0.528 * components["gmi"]
        + 0.404 * components["aqi"]
        + 0.892 * components["sgi"]
        + 0.115 * components["depi"]
        - 0.172 * components["sgai"]
        + 4.679 * components["tata"]
        - 0.327 * components["lvgi"]
    )
    return {
        "m": m_value,
        "flag": m_value > -2.22,
        "flag_basis": "beneish_1999_us_reference_line",
        "flag_validated_for_a_share": False,
        "flag_confidence": "low",
        "flag_interpretation": "reference_line_not_manipulation_label",
        "threshold_references": [
            {
                "threshold": -2.22,
                "basis": "beneish_1999_us",
                "exceeded": m_value > -2.22,
                "validated_for_a_share": False,
                "confidence": "low",
                "interpretation": "reference_line_not_manipulation_label",
            },
            {
                "threshold": -1.78,
                "basis": "alternative_reference_line",
                "exceeded": m_value > -1.78,
                "validated_for_a_share": False,
                "confidence": "low",
                "interpretation": "reference_line_not_manipulation_label",
            },
        ],
        "status": "ok",
        "available_components": 8,
        "max_components": 8,
        "components": components,
        "missing": [],
        "source": BENEISH_SOURCE,
    }


def _component(value: float | None, threshold: float, *, op: str, missing: list[str]) -> dict[str, Any]:
    if value is None:
        return {"score": 0, "value": None, "passed": None, "missing": missing}
    passed = _compare(value, threshold, op)
    return {"score": 1 if passed else 0, "value": value, "passed": passed, "missing": []}


def _component_delta(curr: float | None, prev: float | None, *, op: str, missing: list[str]) -> dict[str, Any]:
    if curr is None or prev is None:
        return {"score": 0, "current": curr, "previous": prev, "delta": None, "passed": None, "missing": missing}
    delta = curr - prev
    passed = _compare(curr, prev, op)
    return {"score": 1 if passed else 0, "current": curr, "previous": prev, "delta": delta, "passed": passed, "missing": []}


def _component_compare(left: float | None, right: float | None, *, op: str, missing: list[str]) -> dict[str, Any]:
    if left is None or right is None:
        return {"score": 0, "left": left, "right": right, "passed": None, "missing": missing}
    passed = _compare(left, right, op)
    return {"score": 1 if passed else 0, "left": left, "right": right, "passed": passed, "missing": []}


def _compare(left: float, right: float, op: str) -> bool:
    if op == "gt":
        return left > right
    if op == "lt":
        return left < right
    if op == "le":
        return left <= right
    raise ValueError(f"unsupported comparison operator: {op}")


def _first(row: dict[str, Any], *keys: str) -> float | None:
    for key in keys:
        value = _to_float(row.get(key))
        if value is not None:
            return value
    return None


def _ratio(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or denominator in (None, 0):
        return None
    return numerator / denominator


def _positive_ratio(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or not _is_positive(denominator):
        return None
    return numerator / denominator


def _safe_div(numerator: float | None, denominator: float | None) -> float | None:
    return _ratio(numerator, denominator)


def _beneish_index(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or not _is_positive(denominator):
        return None
    return _clamp(
        numerator / denominator,
        fund_score_cfg.FUND_SCORE_BENEISH_INDEX_MIN,
        fund_score_cfg.FUND_SCORE_BENEISH_INDEX_MAX,
    )


def _beneish_tata(row: dict[str, Any]) -> float | None:
    net_income = _net_income(row)
    cashflow = _cashflow_from_operations(row)
    if net_income is None or cashflow is None:
        return None
    total_assets = _total_assets(row)
    if not _is_positive(total_assets):
        return None
    return _clamp(
        (net_income - cashflow) / total_assets,
        fund_score_cfg.FUND_SCORE_BENEISH_TATA_MIN,
        fund_score_cfg.FUND_SCORE_BENEISH_TATA_MAX,
    )


def _is_positive(value: float | None) -> bool:
    return value is not None and value > fund_score_cfg.FUND_SCORE_BENEISH_EPSILON


def _clamp(value: float, low: float, high: float) -> float:
    if low > high:
        raise ValueError("Beneish clamp lower bound cannot exceed upper bound")
    return max(low, min(high, value))


def _net_income(row: dict[str, Any]) -> float | None:
    return _first(row, "net_income", "n_income_attr_p", "n_income")


def _total_assets(row: dict[str, Any]) -> float | None:
    return _first(row, "total_assets")


def _total_liabilities(row: dict[str, Any]) -> float | None:
    return _first(row, "total_liab", "total_liabilities")


def _roa(row: dict[str, Any]) -> float | None:
    direct = _first(row, "roa")
    if direct is not None:
        return direct
    return _ratio(_net_income(row), _total_assets(row))


def _cashflow_from_operations(row: dict[str, Any]) -> float | None:
    return _first(row, "operating_cash_flow", "n_cashflow_act", "cfo")


def _working_capital(row: dict[str, Any]) -> float | None:
    direct = _first(row, "working_capital")
    if direct is not None:
        return direct
    current_assets = _first(row, "total_cur_assets", "current_assets")
    current_liabilities = _first(row, "total_cur_liab", "current_liabilities")
    if current_assets is None or current_liabilities is None:
        return None
    return current_assets - current_liabilities


def _retained_earnings(row: dict[str, Any]) -> float | None:
    direct = _first(row, "retained_earnings")
    if direct is not None:
        return direct
    undistr = _first(row, "undistr_porfit")
    surplus = _first(row, "surplus_rese")
    if undistr is None or surplus is None:
        return None
    return undistr + surplus


def _ebit(row: dict[str, Any]) -> float | None:
    direct = _first(row, "ebit")
    if direct is not None:
        return direct
    # Approved A-share statement schema does not persist finance expense in this
    # pass, so EBIT uses operating profit with total profit as a fallback proxy.
    return _first(row, "operate_profit", "total_profit")


def _book_equity(row: dict[str, Any]) -> float | None:
    return _first(row, "book_equity", "total_hldr_eqy_inc_min_int", "total_hldr_eqy_exc_min_int")


def _receivables(row: dict[str, Any]) -> float | None:
    return _first(row, "accounts_receiv", "accounts_receivable", "acct_rcv")


def _receivables_ratio(row: dict[str, Any]) -> float | None:
    return _positive_ratio(_receivables(row), _revenue(row))


def _asset_quality_index_base(row: dict[str, Any]) -> float | None:
    total_assets = _total_assets(row)
    current_assets = _first(row, "total_cur_assets", "current_assets")
    ppe = _first(row, "ppe", "fix_assets", "fixed_assets")
    if not _is_positive(total_assets) or current_assets is None or ppe is None:
        return None
    return 1 - (current_assets + ppe) / total_assets


def _depreciation(row: dict[str, Any]) -> float | None:
    return _first(row, "depreciation", "depr_fa_coga_dpba", "depr_exp")


def _ppe(row: dict[str, Any]) -> float | None:
    return _first(row, "ppe", "fix_assets", "fixed_assets")


def _depreciation_rate(row: dict[str, Any]) -> float | None:
    depreciation = _depreciation(row)
    ppe = _ppe(row)
    if not _is_positive(depreciation) or ppe is None or not _is_positive(depreciation + ppe):
        return None
    rate = depreciation / (depreciation + ppe)
    return rate if _is_positive(rate) else None


def _sga(row: dict[str, Any]) -> float | None:
    direct = _first(row, "sga_expense", "selling_general_admin_expense", "sg_and_a")
    if direct is not None:
        return direct
    sell = _first(row, "sell_exp", "selling_expense")
    admin = _first(row, "admin_exp", "admin_expense")
    if sell is None or admin is None:
        return None
    return sell + admin


def _sga_ratio(row: dict[str, Any]) -> float | None:
    return _positive_ratio(_sga(row), _revenue(row))


def _leverage_ratio(row: dict[str, Any]) -> float | None:
    return _positive_ratio(_total_liabilities(row), _total_assets(row))


def _long_term_debt_ratio(row: dict[str, Any]) -> float | None:
    direct = _first(row, "long_term_debt_ratio")
    if direct is not None:
        return direct
    long_debt = _first(row, "long_term_debt", "total_non_current_liab", "non_current_liab", "lt_borr")
    return _ratio(long_debt, _total_assets(row))


def _current_ratio(row: dict[str, Any]) -> float | None:
    direct = _first(row, "current_ratio")
    if direct is not None:
        return direct
    return _ratio(_first(row, "total_cur_assets"), _first(row, "total_cur_liab"))


def _shares_outstanding(row: dict[str, Any]) -> float | None:
    return _first(row, "shares_outstanding", "total_share", "share_capital", "cap_rese")


def _gross_margin(row: dict[str, Any]) -> float | None:
    direct = _first(row, "gross_margin", "grossprofit_margin")
    if direct is not None:
        return direct
    revenue = _revenue(row)
    cost = _first(row, "oper_cost", "total_oper_cost")
    if revenue is None or cost is None:
        return None
    return _ratio(revenue - cost, revenue)


def _beneish_gross_margin(row: dict[str, Any]) -> float | None:
    revenue = _revenue(row)
    cost = _first(row, "oper_cost", "total_oper_cost")
    if not _is_positive(revenue) or cost is None:
        return None
    margin = (revenue - cost) / revenue
    return margin if _is_positive(margin) else None


def _revenue(row: dict[str, Any]) -> float | None:
    return _first(row, "revenue", "total_revenue")


def _positive_revenue(row: dict[str, Any]) -> float | None:
    value = _revenue(row)
    return value if _is_positive(value) else None


def _asset_turnover(row: dict[str, Any]) -> float | None:
    direct = _first(row, "asset_turnover")
    if direct is not None:
        return direct
    return _ratio(_revenue(row), _total_assets(row))
