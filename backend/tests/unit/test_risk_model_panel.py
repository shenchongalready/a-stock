from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from src.quant.risk_model.panel import assemble_estimation_panel_from_rows
from src.repositories import risk_model_repository
from src.services.factor import risk_model_service
from src.services.factor.risk_model_service_parts import compute as rms_compute, persist as rms_persist, bulk as rms_bulk  # noqa: F401 B2 拆分:mock 靶随被测函数落各 part


pytestmark = pytest.mark.unit


def _row(ts_code: str, **overrides):
    base = {
        "ts_code": ts_code,
        "name": "平安银行",
        "status": "L",
        "list_date": date(1991, 4, 3),
        "trade_date": date(2026, 6, 16),
        "prev_trade_date": date(2026, 6, 15),
        "close": 11.0,
        "prev_close": 10.0,
        "pre_close": 10.0,
        "pct_chg": 10.0,
        "amount": 100.0,
        "avg_amount": 100.0,
        "adj_factor": 2.0,
        "prev_adj_factor": 2.0,
        "total_mv": 100.0,
        "circ_mv": 80.0,
        "pb": 1.1,
        "pe_ttm": 8.5,
        "turnover_rate": 1.2,
        "roe": 12.0,
    }
    return {**base, **overrides}


def test_rm1_estimation_panel_computes_qfq_excess_and_filters_missing() -> None:
    as_of = date(2026, 6, 16)
    rows = [
        _row("000001.SZ", close=11.0, prev_close=10.0, total_mv=100.0),
        _row("000002.SZ", name="*ST测试", close=21.0, prev_close=20.0, total_mv=300.0),
        _row("000003.SZ", prev_adj_factor=None, total_mv=200.0),
        _row("000004.SZ", list_date=date(2026, 6, 1), total_mv=50.0),
    ]
    industries = {
        "000001.SZ": {"industry_code": "801780.SI", "industry_name": "银行"},
        "000002.SZ": {"industry_code": "801010.SI", "industry_name": "农林牧渔"},
        "000003.SZ": {"industry_code": "801020.SI", "industry_name": "采掘"},
        "000004.SZ": {"industry_code": "801030.SI", "industry_name": "化工"},
    }
    benchmarks = {"000300.SH": [{"ts_code": "000001.SZ", "weight": 0.8, "in_date": date(2026, 1, 1)}]}

    panel = assemble_estimation_panel_from_rows(rows, as_of=as_of, industries=industries, benchmark_memberships=benchmarks)

    by_code = {row["ts_code"]: row for row in panel["rows"]}
    expected_market = (math.log(11 / 10) * 100.0 + math.log(21 / 20) * 300.0 + math.log(11 / 10) * 50.0) / 450.0
    assert panel["market_ret"] == expected_market
    assert by_code["000001.SZ"]["in_universe"] is True
    assert by_code["000001.SZ"]["excess_ret"] == math.log(11 / 10) - expected_market
    assert by_code["000001.SZ"]["benchmark_memberships"][0]["index_code"] == "000300.SH"
    assert by_code["000002.SZ"]["in_universe"] is False
    assert "not_tradable" in by_code["000002.SZ"]["missing_reasons"]
    assert by_code["000003.SZ"]["in_universe"] is False
    assert "missing_qfq_return" in by_code["000003.SZ"]["missing_reasons"]
    assert by_code["000004.SZ"]["in_universe"] is False
    assert "not_tradable" in by_code["000004.SZ"]["missing_reasons"]


def test_rm5_panel_preserves_batch_histories_for_style_exposures() -> None:
    panel = assemble_estimation_panel_from_rows(
        [
            _row(
                "000001.SZ",
                return_history=[0.01, 0.02],
                market_return_history=[0.005, 0.006],
                excess_return_history=[0.005, 0.014],
                turnover_history=[0.4, 0.5],
                total_revenue_history=[100.0, 120.0],
                n_income_attr_p_history=[10.0, 13.0],
                eps_history=[0.5, 0.7],
            )
        ],
        as_of=date(2026, 6, 16),
        industries={"000001.SZ": {"industry_code": "801780.SI", "industry_name": "银行"}},
        benchmark_memberships={},
    )

    raw = panel["rows"][0]["raw_descriptors"]

    assert raw["return_history"] == [0.01, 0.02]
    assert raw["market_return_history"] == [0.005, 0.006]
    assert raw["excess_return_history"] == [0.005, 0.014]
    assert raw["turnover_history"] == [0.4, 0.5]
    assert raw["total_revenue_history"] == [100.0, 120.0]
    assert raw["n_income_attr_p_history"] == [10.0, 13.0]
    assert raw["eps_history"] == [0.5, 0.7]


def test_rp1_bulk_store_slices_trailing_window_and_pit_financials() -> None:
    as_of = date(2026, 1, 10)
    store = risk_model_repository.BulkEstimationPanelStore(
        start_date=as_of,
        end_date=as_of,
        lookback_days=5,
        quote_rows=[
            _row("000001.SZ", trade_date=date(2026, 1, 4), close=9.0, adj_factor=1.0, total_mv=100.0, turnover_rate=0.1),
            _row("000001.SZ", trade_date=date(2026, 1, 9), close=10.0, adj_factor=1.0, total_mv=100.0, turnover_rate=0.2),
            _row("000001.SZ", trade_date=as_of, close=11.0, adj_factor=1.0, total_mv=100.0, turnover_rate=0.3),
            _row("000002.SZ", trade_date=date(2026, 1, 9), close=20.0, adj_factor=1.0, total_mv=300.0, turnover_rate=0.4),
            _row("000002.SZ", trade_date=as_of, close=22.0, adj_factor=1.0, total_mv=300.0, turnover_rate=0.5),
        ],
        financial_indicator_rows=[
            {"ts_code": "000001.SZ", "end_date": date(2025, 9, 30), "ann_date": date(2026, 1, 9), "eps": 0.7, "roe": 8.0},
            {"ts_code": "000001.SZ", "end_date": date(2025, 12, 31), "ann_date": date(2026, 1, 11), "eps": 9.9, "roe": 99.0},
        ],
        income_rows=[
            {"ts_code": "000001.SZ", "end_date": date(2025, 9, 30), "ann_date": date(2026, 1, 9), "total_revenue": 120.0, "n_income_attr_p": 12.0},
            {"ts_code": "000001.SZ", "end_date": date(2025, 12, 31), "ann_date": date(2026, 1, 11), "total_revenue": 999.0, "n_income_attr_p": 99.0},
        ],
    )

    rows = {row["ts_code"]: row for row in store.rows_for_as_of(as_of)}
    row = rows["000001.SZ"]
    expected_ret = math.log(11.0 / 10.0)
    other_ret = math.log(22.0 / 20.0)
    expected_market = (expected_ret * 100.0 + other_ret * 300.0) / 400.0

    assert row["prev_trade_date"] == date(2026, 1, 9)
    assert row["return_history"] == [pytest.approx(expected_ret, abs=1e-12)]
    assert row["market_return_history"] == [pytest.approx(expected_market, abs=1e-12)]
    assert row["excess_return_history"] == [pytest.approx(expected_ret - expected_market, abs=1e-12)]
    assert row["turnover_history"] == [0.3]
    assert row["roe"] == 8.0
    assert row["eps"] == 0.7
    assert row["eps_history"] == [0.7]
    assert row["total_revenue_history"] == []
    assert row["n_income_attr_p_history"] == []
    assert row["revenue_growth"] is None
    assert row["earnings_growth"] is None


def test_rp1_bulk_service_uses_pit_industries_and_benchmarks(monkeypatch) -> None:
    as_of = date(2026, 1, 10)
    store = risk_model_repository.BulkEstimationPanelStore(
        start_date=as_of,
        end_date=as_of,
        lookback_days=5,
        quote_rows=[
            _row("000001.SZ", trade_date=date(2026, 1, 9), close=10.0, adj_factor=1.0, total_mv=100.0),
            _row("000001.SZ", trade_date=as_of, close=11.0, adj_factor=1.0, total_mv=100.0),
        ],
    )
    calls = {}

    def fake_industries(ts_codes, passed_as_of, *, level=1):
        calls["industries"] = (ts_codes, passed_as_of, level)
        return {"000001.SZ": {"industry_code": "801780.SI", "industry_name": "银行"}}

    def fake_benchmarks(passed_as_of, *, index_codes):
        calls["benchmarks"] = (passed_as_of, index_codes)
        return {"000300.SH": [{"ts_code": "000001.SZ", "weight": 1.0, "in_date": date(2026, 1, 1)}]}

    monkeypatch.setattr(risk_model_repository, "industries_as_of", fake_industries)
    monkeypatch.setattr(risk_model_repository, "benchmark_memberships_as_of", fake_benchmarks)

    panel = risk_model_service.assemble_bulk_estimation_panel(store, as_of, benchmark_index_codes=("000300.SH",), industry_level=1)

    assert panel["universe_count"] == 1
    assert panel["rows"][0]["industry_code"] == "801780.SI"
    assert panel["rows"][0]["benchmark_memberships"][0]["index_code"] == "000300.SH"
    assert calls["industries"] == (["000001.SZ"], as_of, 1)
    assert calls["benchmarks"] == (as_of, ("000300.SH",))


def test_rp2_bulk_direct_descriptors_match_history_path(monkeypatch) -> None:
    start = date(2026, 1, 1)
    as_of = start + timedelta(days=59)
    quote_rows = []
    for idx in range(8):
        code = f"00000{idx + 1}.SZ"
        for day in range(60):
            trade_date = start + timedelta(days=day)
            price = 10.0 + idx + day * (0.03 + idx * 0.002) + math.sin((day + idx) / 5.0) * 0.1
            quote_rows.append(
                _row(
                    code,
                    trade_date=trade_date,
                    close=price,
                    adj_factor=1.0,
                    total_mv=100.0 + idx * 50.0,
                    turnover_rate=0.2 + idx * 0.03 + day * 0.001,
                    list_date=date(1991, 4, 3),
                )
            )
    store = risk_model_repository.BulkEstimationPanelStore(
        start_date=as_of,
        end_date=as_of,
        lookback_days=80,
        quote_rows=quote_rows,
    )
    industries = {f"00000{idx + 1}.SZ": {"industry_code": "801780.SI", "industry_name": "银行"} for idx in range(8)}
    monkeypatch.setattr(risk_model_repository, "industries_as_of", lambda ts_codes, passed_as_of, level=1: industries)
    monkeypatch.setattr(risk_model_repository, "benchmark_memberships_as_of", lambda passed_as_of, index_codes: {})

    with_histories = risk_model_service.assemble_bulk_estimation_panel(store, as_of, include_return_histories=True)
    direct_only = risk_model_service.assemble_bulk_estimation_panel(store, as_of, include_return_histories=False)
    history_exposures = risk_model_service.build_style_exposures(with_histories)
    direct_exposures = risk_model_service.build_style_exposures(direct_only)

    assert "return_history" in with_histories["rows"][0]["raw_descriptors"]
    assert "return_history" not in direct_only["rows"][0]["raw_descriptors"]
    assert "beta_252d_hl63" in direct_only["rows"][0]["raw_descriptors"]
    for left, right in zip(history_exposures["rows"], direct_exposures["rows"], strict=True):
        assert left["ts_code"] == right["ts_code"]
        for factor in ("beta", "momentum", "residual_volatility", "liquidity"):
            assert left["exposures"][factor] == pytest.approx(right["exposures"][factor], abs=1e-12)


def test_rm1_service_uses_pit_repository_for_industries_and_benchmarks(monkeypatch) -> None:
    calls = {}

    monkeypatch.setattr(risk_model_repository, "load_estimation_panel_rows", lambda as_of, include_histories=False: [_row("000001.SZ")])

    def fake_industries(ts_codes, as_of, *, level=1):
        calls["industries"] = (ts_codes, as_of, level)
        return {"000001.SZ": {"industry_code": "801780.SI", "industry_name": "银行"}}

    def fake_benchmarks(as_of, *, index_codes):
        calls["benchmarks"] = (as_of, index_codes)
        return {"000300.SH": [{"ts_code": "000001.SZ", "weight": 1.0}]}

    monkeypatch.setattr(risk_model_repository, "industries_as_of", fake_industries)
    monkeypatch.setattr(risk_model_repository, "benchmark_memberships_as_of", fake_benchmarks)

    panel = risk_model_service.assemble_estimation_panel("2026-06-16", benchmark_index_codes=("000300.SH",), industry_level=1)

    assert panel["universe_count"] == 1
    assert calls["industries"] == (["000001.SZ"], date(2026, 6, 16), 1)
    assert calls["benchmarks"] == (date(2026, 6, 16), ("000300.SH",))


def test_rm1_repository_financial_joins_are_announcement_date_gated() -> None:
    # B1 拆分:SQL 从单文件搬入 risk_model_repository_parts/ 子包;读全子包核 ann_date gating 不变。
    import glob

    source = "".join(
        open(path, encoding="utf-8").read()
        for path in sorted(glob.glob("src/repositories/risk_model_repository_parts/*.py"))
    )
    assert source.count("ann_date <= :as_of") >= 4
    assert source.count("ann_date <= :end_date") >= 4
    assert "_latest_announced_row" in source
    assert "fi.ann_date IS NOT NULL" in source
    assert "inc.ann_date IS NOT NULL" in source
    assert "bal.ann_date IS NOT NULL" in source
    assert "cf.ann_date IS NOT NULL" in source
    assert "h.trade_date <= q.trade_date" in source
    assert "q.trade_date = :as_of" in source  # 截面 PIT 锚:面板取 as_of 当日 quote(= 非 <=;旧 golden 滞后已更新)


def test_rm3_service_defaults_to_previous_trade_date_exposures(monkeypatch) -> None:
    calls = {}
    exposure_date = date(2026, 6, 15)
    return_date = date(2026, 6, 16)
    monkeypatch.setattr(risk_model_repository, "previous_trade_date", lambda as_of: exposure_date)
    monkeypatch.setattr(risk_model_repository, "factor_exposures_as_of", lambda as_of, exact=True: [])

    def fake_exposures(as_of):
        calls["exposure_as_of"] = as_of
        return {
            "as_of": exposure_date.isoformat(),
            "rows": [
                {"ts_code": "000001.SZ", "industry_code": "801010.SI", "mcap": 100.0, "exposures": {"size": -1.0}},
                {"ts_code": "000002.SZ", "industry_code": "801010.SI", "mcap": 100.0, "exposures": {"size": -0.3}},
                {"ts_code": "000003.SZ", "industry_code": "801010.SI", "mcap": 100.0, "exposures": {"size": 0.4}},
                {"ts_code": "000004.SZ", "industry_code": "801010.SI", "mcap": 100.0, "exposures": {"size": 1.1}},
            ],
        }

    def fake_panel(as_of, include_histories=False):
        calls["return_as_of"] = (as_of, include_histories)
        return {
            "as_of": return_date.isoformat(),
            "rows": [
                {"ts_code": "000001.SZ", "excess_ret": -0.04},
                {"ts_code": "000002.SZ", "excess_ret": -0.012},
                {"ts_code": "000003.SZ", "excess_ret": 0.016},
                {"ts_code": "000004.SZ", "excess_ret": 0.044},
            ],
        }

    monkeypatch.setattr(rms_compute, "assemble_style_exposures", fake_exposures)
    monkeypatch.setattr(risk_model_repository, "load_fast_return_panel", fake_panel)

    result = risk_model_service.estimate_cross_section_factor_returns(return_date)

    assert calls["exposure_as_of"] == exposure_date
    assert calls["return_as_of"] == (return_date, False)
    assert result["exposure_as_of"] == "2026-06-15"
    assert result["factor_returns"]["styles"]["size"] == pytest.approx(0.04, abs=1e-12)
