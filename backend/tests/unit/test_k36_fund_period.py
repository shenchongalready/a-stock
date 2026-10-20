from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, timezone
import os
import time

import numpy as np
import pytest

from src.quant.fundamental_scores import piotroski_f_score
from src.quant.fundamental_ttm import (
    cmra_cumulative_path,
    rebuild_ttm_flows,
    strict_previous_year_period,
    ttm_yoy,
)
from src.quant.risk_model.exposures import _cash_earnings_to_price, _cmra
from src.api.response_models import (
    AcademicFundamentalScoreProjection,
    FactorSnapshot,
    ValuationVerdict,
)
from src.repositories.risk_model_repository_parts.helpers import _rolling_cmra
from src.repositories.risk_model_repository_parts.helpers import _canonical_ttm_descriptors
from src.services.account import valuation_service
from src.services.factor import factor_service
from src.services.factor.factor_parts import context as factor_context
from src.services.factor.factor_parts import context_batch as factor_context_batch
from src.services.factor.factor_parts.context import _income_growth, _statement_metrics
from src.services.fundamental import fundamental_score_service
from src.services.fundamental.fundamental_score_service import (
    compute_academic_fundamental_scores,
    compute_academic_fundamental_scores_from_rows,
)
from src.utils.dates import shanghai_business_date


pytestmark = pytest.mark.unit


def _flow(period: str, *, revenue: float, profit: float, cfo: float) -> dict[str, object]:
    return {
        "end_date": period,
        "total_revenue": revenue,
        "oper_cost": revenue * 0.6,
        "sell_exp": revenue * 0.04,
        "admin_exp": revenue * 0.02,
        "depr_fa_coga_dpba": revenue * 0.03,
        "n_cashflow_act": cfo,
        "n_income_attr_p": profit,
        "operate_profit": profit * 1.2,
    }


def _nine_periods() -> dict[str, dict[str, object]]:
    rows = [
        _flow("2026-09-30", revenue=900, profit=90, cfo=80),
        _flow("2026-06-30", revenue=580, profit=58, cfo=50),
        _flow("2026-03-31", revenue=280, profit=28, cfo=24),
        _flow("2025-12-31", revenue=1_000, profit=100, cfo=92),
        _flow("2025-09-30", revenue=720, profit=72, cfo=65),
        _flow("2025-06-30", revenue=470, profit=47, cfo=42),
        _flow("2025-03-31", revenue=220, profit=22, cfo=20),
        _flow("2024-12-31", revenue=800, profit=80, cfo=75),
        _flow("2024-09-30", revenue=600, profit=60, cfo=56),
    ]
    return {str(row["end_date"]): row for row in rows}


def test_ninth_period_is_required_for_dual_ttm_yoy() -> None:
    periods = _nine_periods()

    current = rebuild_ttm_flows(periods, anchor_period="2026-09-30")
    previous = rebuild_ttm_flows(periods, anchor_period="2025-09-30")
    yoy = ttm_yoy(periods, anchor_period="2026-09-30", field="n_income_attr_p")

    assert current["flows"]["n_income_attr_p"]["value"] == pytest.approx(118)
    assert previous["flows"]["n_income_attr_p"]["value"] == pytest.approx(92)
    assert yoy["growth"] == pytest.approx(26 / 92)
    assert yoy["source_periods"]["previous"] == {
        "anchor": "2025-09-30",
        "previous_fy": "2024-12-31",
        "previous_same_period": "2024-09-30",
    }

    without_ninth = dict(periods)
    without_ninth.pop("2024-09-30")
    missing = ttm_yoy(without_ninth, anchor_period="2026-09-30", field="n_income_attr_p")
    assert missing["growth"] is None
    assert "missing_previous_ttm" in missing["missing"]


def test_strict_yoy_rejects_adjacent_two_year_and_leap_substitution() -> None:
    periods = _nine_periods()
    periods.pop("2025-09-30")
    periods["2024-09-30"] = _flow("2024-09-30", revenue=600, profit=60, cfo=56)

    assert ttm_yoy(periods, anchor_period="2026-09-30", field="revenue")["growth"] is None
    assert strict_previous_year_period("2024-02-29") is None


def test_academic_models_gate_independently_at_latest_anchor() -> None:
    current_income = _flow("2025-12-31", revenue=1_000, profit=100, cfo=120)
    previous_income = _flow("2024-12-31", revenue=900, profit=80, cfo=90)
    current_income.pop("sell_exp")
    current_income.pop("admin_exp")
    current_income.pop("depr_fa_coga_dpba")
    previous_income.pop("sell_exp")
    previous_income.pop("admin_exp")
    previous_income.pop("depr_fa_coga_dpba")
    balances = [
        {
            "end_date": "2025-12-31",
            "total_assets": 1_000,
            "total_liab": 400,
            "total_cur_assets": 400,
            "total_cur_liab": 200,
            "total_hldr_eqy_inc_min_int": 600,
            "undistr_porfit": 100,
            "surplus_rese": 20,
            "long_term_debt": 100,
            "total_share": 100,
            "accounts_receiv": 100,
            "fix_assets": 400,
        },
        {
            "end_date": "2024-12-31",
            "total_assets": 900,
            "total_liab": 380,
            "total_cur_assets": 360,
            "total_cur_liab": 190,
            "total_hldr_eqy_inc_min_int": 520,
            "undistr_porfit": 80,
            "surplus_rese": 20,
            "long_term_debt": 110,
            "total_share": 100,
            "accounts_receiv": 90,
            "fix_assets": 380,
        },
    ]
    original = deepcopy([current_income, previous_income])

    result = compute_academic_fundamental_scores_from_rows(
        income_statements=[current_income, previous_income],
        balance_sheets=balances,
        cashflow_statements=[
            {"end_date": "2025-12-31", "n_cashflow_act": 120},
            {"end_date": "2024-12-31", "n_cashflow_act": 90},
        ],
    )

    assert result["current_period"] == "2025-12-31"
    assert result["scores"]["altman_z_score"]["status"] == "ok"
    assert result["scores"]["beneish_m_score"]["status"] == "insufficient_data"
    assert result["scores"]["piotroski_f_score"]["status"] in {"partial", "ok"}
    assert [current_income, previous_income] == original
    assert AcademicFundamentalScoreProjection.model_validate(result).period_basis == "ttm"


def test_latest_vintage_wins_and_cross_table_periods_do_not_fallback() -> None:
    current = _flow("2025-12-31", revenue=1_000, profit=100, cfo=120)
    stale_vintage = _flow("2025-12-31", revenue=9_999, profit=999, cfo=999)
    prior = _flow("2024-12-31", revenue=900, profit=80, cfo=90)

    result = compute_academic_fundamental_scores_from_rows(
        income_statements=[current, stale_vintage, prior],
        balance_sheets=[
            {
                "end_date": "2024-12-31",
                "total_assets": 900,
                "total_liab": 400,
                "total_cur_assets": 350,
                "total_cur_liab": 180,
                "total_hldr_eqy_inc_min_int": 500,
            }
        ],
        cashflow_statements=[
            {"end_date": "2025-12-31", "n_cashflow_act": 120},
            {"end_date": "2024-12-31", "n_cashflow_act": 90},
        ],
    )

    assert result["ttm_flows"]["current"]["flows"]["n_income_attr_p"]["value"] == 100
    assert result["scores"]["altman_z_score"]["status"] == "insufficient_data"
    assert "x1_working_capital_to_assets" in result["scores"]["altman_z_score"]["missing"]


@pytest.mark.parametrize(
    ("available", "status"),
    [(0, "insufficient_data"), *[(value, "partial") for value in range(1, 9)], (9, "ok")],
)
def test_piotroski_missing_components_are_unknown_not_normalized(
    available: int,
    status: str,
) -> None:
    current: dict[str, float] = {}
    previous: dict[str, float] = {}
    if available in {1, 2}:
        current["n_cashflow_act"] = 12
        if available == 2:
            current["current_ratio"] = 2
            previous["current_ratio"] = 1.5
    elif available >= 3:
        current.update(n_income_attr_p=10, total_assets=100, n_cashflow_act=12)
        if available >= 4:
            previous.update(n_income_attr_p=8, total_assets=100)
        if available >= 5:
            current["long_term_debt"] = 10
            previous["long_term_debt"] = 12
        if available >= 6:
            current["current_ratio"] = 2
            previous["current_ratio"] = 1.5
        if available >= 7:
            current["total_share"] = 10
            previous["total_share"] = 10
        if available >= 8:
            current["grossprofit_margin"] = 0.4
            previous["grossprofit_margin"] = 0.35
        if available >= 9:
            current["total_revenue"] = 100
            previous["total_revenue"] = 90
    result = piotroski_f_score(current, previous)
    assert result["available_components"] == available
    assert result["status"] == status
    if available == 0:
        assert result["score"] is None


class _Store:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows
        self.calls: list[dict[str, object]] = []

    def list_income_statements(self, **kwargs: object) -> list[dict[str, object]]:
        self.calls.append(kwargs)
        return self.rows


@pytest.mark.parametrize(
    ("current", "previous", "growth", "status", "reason"),
    [
        (120.0, 100.0, 20.0, "ok", "ok"),
        (0.0, 100.0, -100.0, "ok", "ok"),
        (-20.0, 100.0, -120.0, "ok", "ok"),
        (100.0, 0.0, None, "not_comparable", "non_positive_previous_ttm"),
        (100.0, -10.0, None, "not_comparable", "non_positive_previous_ttm"),
    ],
)
def test_garp_uses_positive_previous_ttm_base(
    monkeypatch: pytest.MonkeyPatch,
    current: float,
    previous: float,
    growth: float | None,
    status: str,
    reason: str,
) -> None:
    store = _Store(
        [
            _flow("2025-12-31", revenue=1_000, profit=current, cfo=80),
            _flow("2024-12-31", revenue=900, profit=previous, cfo=70),
        ]
    )
    monkeypatch.setattr(valuation_service, "_FUNDAMENTAL_STORE", store)
    monkeypatch.setattr(valuation_service, "_resolve_ts_code", lambda code: code)
    monkeypatch.setattr(valuation_service, "_latest_pe_ttm", lambda code: (20.0, "2026-07-23"))
    monkeypatch.setattr(valuation_service, "shanghai_business_date", lambda: date(2026, 7, 23))

    result = valuation_service.analyze_valuation("000001.SZ")

    assert result["growth_pct"] == pytest.approx(growth) if growth is not None else result["growth_pct"] is None
    assert result["growth_provenance"]["status"] == status
    assert result["growth_provenance"]["reason_code"] == reason
    assert result["peg"] is None if growth is None or growth <= 0 else result["peg"] == pytest.approx(20 / growth)
    assert set(result) == {
        "ts_code",
        "latest_trade_date",
        "pe_ttm",
        "growth_pct",
        "growth_provenance",
        "peg",
        "pe_anchor",
        "anchor_deviation_pct",
        "years_to_anchor",
        "verdict",
        "reason",
        "samples",
        "fetched_at",
    }
    assert store.calls == [
        {
            "ts_code": "000001.SZ",
            "limit": 9,
            "as_of_date": date(2026, 7, 23),
        }
    ]


def test_garp_future_announcement_is_excluded_by_explicit_as_of(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class PitStore(_Store):
        def list_income_statements(self, **kwargs: object) -> list[dict[str, object]]:
            self.calls.append(kwargs)
            as_of = kwargs["as_of_date"]
            assert isinstance(as_of, date)
            return [
                row
                for row in self.rows
                if date.fromisoformat(str(row["ann_date"])) <= as_of
            ]

    store = PitStore(
        [
            {
                **_flow("2026-12-31", revenue=1_500, profit=300, cfo=250),
                "ann_date": "2027-03-31",
            },
            {
                **_flow("2025-12-31", revenue=1_000, profit=120, cfo=80),
                "ann_date": "2026-03-31",
            },
            {
                **_flow("2024-12-31", revenue=900, profit=100, cfo=70),
                "ann_date": "2025-03-31",
            },
        ]
    )
    monkeypatch.setattr(valuation_service, "_FUNDAMENTAL_STORE", store)
    monkeypatch.setattr(valuation_service, "_resolve_ts_code", lambda code: code)
    monkeypatch.setattr(valuation_service, "_latest_pe_ttm", lambda code: (20.0, "2026-07-23"))
    monkeypatch.setattr(
        valuation_service,
        "shanghai_business_date",
        lambda: (_ for _ in ()).throw(AssertionError("explicit as_of must win")),
    )

    result = valuation_service.analyze_valuation(
        "000001.SZ",
        as_of_date=date(2026, 7, 23),
    )

    assert result["growth_pct"] == pytest.approx(20.0)
    assert result["growth_provenance"]["current_period"] == "2025-12-31"
    assert result["growth_provenance"]["base_period"] == "2024-12-31"
    assert store.calls == [
        {
            "ts_code": "000001.SZ",
            "limit": 9,
            "as_of_date": date(2026, 7, 23),
        }
    ]


def test_holdings_valuation_reuses_one_shanghai_as_of(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock_calls = 0
    valuation_calls: list[tuple[str, date | str | None]] = []

    def _today() -> date:
        nonlocal clock_calls
        clock_calls += 1
        return date(2026, 7, 23)

    def _valuation(
        code: str,
        *,
        pe_anchor: float = valuation_service.PE_ANCHOR,
        as_of_date: date | str | None = None,
    ) -> dict[str, object]:
        valuation_calls.append((code, as_of_date))
        return {"ts_code": code, "pe_ttm": pe_anchor, "verdict": "合理"}

    monkeypatch.setattr(valuation_service, "shanghai_business_date", _today)
    monkeypatch.setattr(valuation_service, "analyze_valuation", _valuation)

    result = valuation_service.analyze_holdings_valuation(
        ["000001.SZ", "600000.SH", "300750.SZ"]
    )

    assert clock_calls == 1
    assert valuation_calls == [
        ("000001.SZ", date(2026, 7, 23)),
        ("600000.SH", date(2026, 7, 23)),
        ("300750.SZ", date(2026, 7, 23)),
    ]
    assert [row["ts_code"] for row in result["details"]] == [
        "000001.SZ",
        "600000.SH",
        "300750.SZ",
    ]


def test_risk_growth_and_cash_use_ttm_and_cmra_uses_cumulative_path() -> None:
    assert _cash_earnings_to_price({"n_cashflow_act": 20, "total_mv": 100}) is None
    assert _cash_earnings_to_price({"ttm_n_cashflow_act": 20, "total_mv": 100}) == pytest.approx(0.2)

    month_sums = [0.0] * 9 + [-1.0, 2.0, 1.0]
    history = [monthly / 21 for monthly in month_sums for _ in range(21)]
    expected = cmra_cumulative_path(history)
    assert expected == pytest.approx(2.0)
    assert _rolling_cmra(np.asarray(history)) == pytest.approx(expected)
    assert _cmra({"excess_return_history": history}) == pytest.approx(expected)


def test_risk_anchor_is_latest_cross_table_period_and_missing_is_not_backfilled() -> None:
    descriptors = _canonical_ttm_descriptors(
        [
            _flow("2025-12-31", revenue=1_000, profit=100, cfo=90),
            _flow("2024-12-31", revenue=900, profit=80, cfo=75),
        ],
        [],
        [{"end_date": "2026-03-31", "eps": 0.5}],
        [],
    )

    assert descriptors["fundamental_anchor_period"] == "2026-03-31"
    assert descriptors["revenue_growth"] is None
    assert descriptors["earnings_growth"] is None
    assert descriptors["ttm_n_cashflow_act"] is None


def test_factor_growth_does_not_fallback_to_adjacent_or_raw_ytd() -> None:
    result = _income_growth(
        [
            _flow("2026-03-31", revenue=300, profit=30, cfo=20),
            _flow("2025-12-31", revenue=1_000, profit=100, cfo=80),
            _flow("2024-03-31", revenue=200, profit=20, cfo=16),
        ]
    )

    assert result["revenue_yoy"] is None
    assert result["net_profit_yoy"] is None
    assert result["method"] is None


def test_academic_store_reads_exactly_nine_periods() -> None:
    class Store:
        def __init__(self) -> None:
            self.limits: list[int] = []

        def _rows(self, **kwargs: object) -> list[dict[str, object]]:
            self.limits.append(int(kwargs["limit"]))
            return []

        list_financial_indicators = _rows
        list_income_statements = _rows
        list_balance_sheets = _rows
        list_cashflow_statements = _rows

    store = Store()
    compute_academic_fundamental_scores("000001.SZ", as_of_date=date(2026, 7, 23), store=store)  # type: ignore[arg-type]
    assert store.limits == [9, 9, 9, 9]


def test_openapi_models_expose_additive_period_evidence() -> None:
    valuation_schema = ValuationVerdict.model_json_schema()
    factor_schema = FactorSnapshot.model_json_schema()

    assert "growth_provenance" in valuation_schema["properties"]
    academic_property = factor_schema["properties"]["academic_fundamental_scores"]
    projection_ref = next(item["$ref"] for item in academic_property["anyOf"] if "$ref" in item)
    projection = factor_schema["$defs"][projection_ref.rsplit("/", 1)[-1]]
    assert set(projection["properties"]) >= {
        "period_basis",
        "current_period",
        "previous_period",
        "scores",
        "confidence",
        "factor_score",
        "risk_signals",
        "ttm_flows",
    }
    scores_ref = projection["properties"]["scores"]["$ref"]
    scores = factor_schema["$defs"][scores_ref.rsplit("/", 1)[-1]]
    assert set(scores["properties"]) == {
        "piotroski_f_score",
        "altman_z_score",
        "beneish_m_score",
    }
    expected_status = {
        "piotroski_f_score": {"ok", "partial", "insufficient_data"},
        "altman_z_score": {"ok", "insufficient_data"},
        "beneish_m_score": {"ok", "insufficient_data"},
    }
    for key, statuses in expected_status.items():
        score_ref = scores["properties"][key]["$ref"]
        score_schema = factor_schema["$defs"][score_ref.rsplit("/", 1)[-1]]
        assert set(score_schema["properties"]["status"]["enum"]) == statuses
        assert set(score_schema["properties"]) >= {
            "available_components",
            "period_basis",
            "current_period",
            "previous_period",
            "source_periods",
        }


def _q1_statement_rows() -> tuple[
    list[dict[str, object]],
    list[dict[str, object]],
    list[dict[str, object]],
]:
    incomes = [
        _flow("2026-03-31", revenue=300, profit=30, cfo=0),
        _flow("2025-12-31", revenue=1_000, profit=100, cfo=0),
        _flow("2025-03-31", revenue=200, profit=20, cfo=0),
    ]
    balances = [
        {
            "end_date": "2026-03-31",
            "total_hldr_eqy_inc_min_int": 600,
            "total_assets": 1_000,
            "total_liab": 400,
        }
    ]
    cashflows = [
        {"end_date": "2026-03-31", "n_cashflow_act": 35, "free_cashflow": 50},
        {"end_date": "2025-12-31", "n_cashflow_act": 90, "free_cashflow": 400},
        {"end_date": "2025-03-31", "n_cashflow_act": 25, "free_cashflow": 40},
    ]
    return incomes, balances, cashflows


def test_statement_anchor_is_latest_legal_period_and_stale_financial_is_missing() -> None:
    incomes, balances, cashflows = _q1_statement_rows()

    result = _statement_metrics(
        {
            "end_date": "2025-12-31",
            "roe": 99,
            "grossprofit_margin": 88,
            "current_ratio": 9,
        },
        incomes,
        balances,
        cashflows,
    )

    assert result["quality"]["end_date"] == "2026-03-31"
    assert result["quality"]["source"] == "derived_from_statements"
    assert result["quality"]["grossprofit_margin"] is None
    assert result["leverage"]["current_ratio"] is None
    assert result["quality"]["roe"] == pytest.approx(110 / 600 * 100)


def test_statement_anchor_can_be_financial_while_older_statements_stay_missing() -> None:
    result = _statement_metrics(
        {
            "end_date": "2026-03-31",
            "roe": 12,
            "grossprofit_margin": 35,
            "current_ratio": 2,
        },
        [_flow("2025-12-31", revenue=1_000, profit=100, cfo=80)],
        [{"end_date": "2025-09-30", "total_assets": 1_000, "total_liab": 400}],
        [{"end_date": "2025-06-30", "n_cashflow_act": 45, "free_cashflow": 20}],
    )

    assert result["quality"]["end_date"] == "2026-03-31"
    assert result["quality"]["roe"] == 12
    assert result["quality"]["netprofit_margin"] is None
    assert result["quality"]["free_cashflow_margin"] is None
    assert result["leverage"]["debt_to_assets"] is None
    assert result["leverage"]["current_ratio"] == 2


def test_four_source_adjacent_periods_are_not_stitched() -> None:
    result = _statement_metrics(
        {"end_date": "2026-03-31", "roe": 10},
        [_flow("2025-12-31", revenue=1_000, profit=100, cfo=80)],
        [{"end_date": "2025-09-30", "total_assets": 1_000, "total_liab": 400}],
        [{"end_date": "2025-06-30", "n_cashflow_act": 45, "free_cashflow": 20}],
    )

    assert result["quality"]["end_date"] == "2026-03-31"
    assert result["quality"]["netprofit_margin"] is None
    assert result["quality"]["ocf_to_profit"] is None
    assert result["leverage"]["debt_to_assets"] is None


def test_free_cashflow_margin_uses_matching_ttm_basis() -> None:
    incomes, balances, cashflows = _q1_statement_rows()
    result = _statement_metrics({}, incomes, balances, cashflows)

    assert result["quality"]["free_cashflow_margin"] == pytest.approx(410 / 1_100 * 100)

    missing_fy = _statement_metrics({}, incomes, balances, [cashflows[0], cashflows[2]])
    assert missing_fy["quality"]["free_cashflow_margin"] is None

    missing_prior = _statement_metrics({}, incomes, balances, [cashflows[0], cashflows[1]])
    assert missing_prior["quality"]["free_cashflow_margin"] is None

    zero_cashflows = [
        {"end_date": "2026-03-31", "n_cashflow_act": 35, "free_cashflow": 10},
        {"end_date": "2025-12-31", "n_cashflow_act": 90, "free_cashflow": 40},
        {"end_date": "2025-03-31", "n_cashflow_act": 25, "free_cashflow": 50},
    ]
    zero = _statement_metrics({}, incomes, balances, zero_cashflows)
    assert zero["quality"]["free_cashflow_margin"] == 0


def test_single_context_passes_one_explicit_pit_date_to_all_statement_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, object]] = []

    def _rows(**kwargs: object) -> list[dict[str, object]]:
        calls.append(kwargs)
        return []

    monkeypatch.setattr(factor_context, "list_daily_basic", lambda *args, **kwargs: [])
    monkeypatch.setattr(factor_context, "list_daily_quotes", lambda *args, **kwargs: [])
    monkeypatch.setattr(factor_context, "get_stock_metadata", lambda *args, **kwargs: {})
    monkeypatch.setattr(factor_context, "list_event_impacts", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        factor_context,
        "load_adjusted_quotes",
        lambda *args, **kwargs: {"rows": []},
    )
    for name in (
        "list_financial_indicators",
        "list_income_statements",
        "list_balance_sheets",
        "list_cashflow_statements",
    ):
        monkeypatch.setattr(factor_context._FUNDAMENTAL_STORE, name, _rows)
    as_of = date(2026, 7, 23)

    result = factor_context._load_stock_context("000001.SZ", as_of_date=as_of)

    assert result["_fundamental_as_of_date"] == as_of
    assert [call["as_of_date"] for call in calls] == [as_of] * 4
    assert [call["limit"] for call in calls] == [9] * 4


def test_batch_pit_filter_precedes_vintage_and_uses_bound_parameter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def _fetch(sql: str, params: dict[str, object]) -> list[dict[str, object]]:
        captured.update(sql=sql, params=params)
        return []

    monkeypatch.setattr(factor_context_batch, "fetch_all", _fetch)
    as_of = date(2026, 7, 23)

    factor_context_batch._batch_fundamentals(
        ["000001.SZ"],
        "income_statements",
        9,
        as_of_date=as_of,
    )

    sql = str(captured["sql"])
    assert "ann_date <= :as_of_date" in sql
    assert sql.index("ann_date <= :as_of_date") < sql.index("ORDER BY ts_code")
    assert captured["params"] == {
        "codes": ["000001.SZ"],
        "limit": 9,
        "as_of_date": as_of,
    }


def test_factor_snapshot_reuses_context_pit_date_for_academic_scores(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}
    context = {
        "basic": {},
        "daily_basic": {},
        "quotes": [{"close": 10, "trade_date": "2026-07-22"}],
        "price_adjustment": {"adjusted": False},
        "financial": {},
        "incomes": [],
        "balances": [],
        "cashflows": [],
        "recent_impacts": [],
        "_fundamental_as_of_date": date(2026, 7, 23),
    }
    monkeypatch.setattr(
        factor_service,
        "compute_academic_fundamental_scores_from_rows",
        lambda **kwargs: captured.update(kwargs) or {"risk_signals": []},
    )
    monkeypatch.setattr(
        factor_service,
        "compute_market_regime",
        lambda: {
            "dynamic_weights": factor_service.FACTOR_WEIGHTS,
            "latest_trade_date": "2026-07-22",
        },
    )
    monkeypatch.setattr(
        factor_service,
        "tradable_snapshot",
        lambda *args, **kwargs: {"is_tradable": True},
    )
    monkeypatch.setattr(
        factor_service,
        "factor_science_predictive_evidence_for_factor",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        factor_service,
        "factor_science_predictive_evidence_payload",
        lambda: {},
    )

    factor_service.compute_factor_snapshot(
        "000001.SZ",
        persist=False,
        stock_context=context,
    )

    assert captured["as_of_date"] == date(2026, 7, 23)


def test_shanghai_fundamental_date_is_process_timezone_independent() -> None:
    fixed = datetime(2026, 7, 22, 16, 30, tzinfo=timezone.utc)
    original = os.environ.get("TZ")
    try:
        observed = []
        for zone in (None, "UTC", "Asia/Shanghai", "Pacific/Honolulu", "Asia/Tokyo"):
            if zone is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = zone
            time.tzset()
            observed.append(factor_context._shanghai_fundamental_date(fixed))
    finally:
        if original is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = original
        time.tzset()

    assert observed == [date(2026, 7, 23)] * 5


def test_shared_shanghai_business_date_crosses_at_utc_1600() -> None:
    assert shanghai_business_date(
        now_utc=datetime(2026, 7, 22, 15, 59, 59, tzinfo=timezone.utc)
    ) == date(2026, 7, 22)
    assert shanghai_business_date(
        now_utc=datetime(2026, 7, 22, 16, 0, tzinfo=timezone.utc)
    ) == date(2026, 7, 23)


def test_academic_default_as_of_is_process_timezone_independent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixed = datetime(2026, 7, 22, 16, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(
        fundamental_score_service,
        "shanghai_business_date",
        lambda: shanghai_business_date(now_utc=fixed),
    )
    original = os.environ.get("TZ")
    observed: list[date] = []
    try:
        for zone in (None, "UTC", "Asia/Shanghai", "Pacific/Honolulu", "Asia/Tokyo"):
            if zone is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = zone
            time.tzset()

            class Store:
                def _rows(self, **kwargs: object) -> list[dict[str, object]]:
                    value = kwargs["as_of_date"]
                    assert isinstance(value, date)
                    observed.append(value)
                    return []

                list_financial_indicators = _rows
                list_income_statements = _rows
                list_balance_sheets = _rows
                list_cashflow_statements = _rows

            result = compute_academic_fundamental_scores(
                "000001.SZ",
                store=Store(),  # type: ignore[arg-type]
            )
            assert result["as_of_date"] == "2026-07-23"
    finally:
        if original is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = original
        time.tzset()

    assert observed == [date(2026, 7, 23)] * 20


def test_academic_explicit_historical_as_of_wins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[date] = []

    class Store:
        def _rows(self, **kwargs: object) -> list[dict[str, object]]:
            value = kwargs["as_of_date"]
            assert isinstance(value, date)
            calls.append(value)
            return []

        list_financial_indicators = _rows
        list_income_statements = _rows
        list_balance_sheets = _rows
        list_cashflow_statements = _rows

    monkeypatch.setattr(
        fundamental_score_service,
        "shanghai_business_date",
        lambda: (_ for _ in ()).throw(AssertionError("explicit as_of must win")),
    )

    result = compute_academic_fundamental_scores(
        "000001.SZ",
        as_of_date=date(2024, 12, 31),
        store=Store(),  # type: ignore[arg-type]
    )

    assert calls == [date(2024, 12, 31)] * 4
    assert result["as_of_date"] == "2024-12-31"
