from datetime import date
from pathlib import Path

import pandas as pd

from src.repositories import timescale_historical_validation_mixin
from src.repositories import fundamental_store
from src.repositories.fundamental_store import FundamentalStore
from src.services.stock import backtest_service, quant_backtest_service
from src.services.portfolio import position_sizing_service
from src.services.factor import factor_service
from src.services.ops import recommendation_service
from src.services.market import tradable_universe_service


def test_qc1_fundamental_reads_are_pit_gated_by_ann_date(monkeypatch):
    captured: dict[str, object] = {}

    def fake_fetch_all(sql, params):
        captured["sql"] = sql
        captured["params"] = params
        return [{"ts_code": params["ts_code"], "end_date": date(2025, 12, 31), "ann_date": params["as_of_date"]}]

    monkeypatch.setattr(fundamental_store, "fetch_all", fake_fetch_all)

    rows = FundamentalStore().list_financial_indicators(
        ts_code="000001.SZ",
        limit=3,
        as_of_date=date(2026, 4, 30),
    )

    assert rows[0]["ann_date"] == date(2026, 4, 30)
    assert captured["params"] == {"ts_code": "000001.SZ", "as_of_date": date(2026, 4, 30), "limit": 3}
    sql = str(captured["sql"])
    assert "ann_date IS NOT NULL" in sql
    assert "ann_date <= :as_of_date" in sql
    assert "ORDER BY end_date DESC" in sql


def test_qc1_pit_evidence_future_report_is_excluded_by_as_of_gate():
    rows = [
        {"end_date": "2026-03-31", "ann_date": "2026-04-30", "roe": 18.0},
        {"end_date": "2025-12-31", "ann_date": "2026-03-28", "roe": 11.0},
    ]
    as_of = "2026-04-15"

    ungated = rows[0]
    gated = [row for row in rows if row["ann_date"] <= as_of][0]

    assert ungated["end_date"] == "2026-03-31"
    assert gated["end_date"] == "2025-12-31"
    assert gated["roe"] != ungated["roe"]


def test_qc1_all_fundamental_readers_share_the_pit_gate():
    source = Path("src/repositories/fundamental_store.py").read_text(encoding="utf-8")
    shared = source[source.index("    def _list_rows(") :]

    for method in (
        "list_financial_indicators",
        "list_income_statements",
        "list_balance_sheets",
        "list_cashflow_statements",
    ):
        block = source[source.index(f"    def {method}(") :]
        assert "return self._list_rows(" in block[: block.index("\n\n    def ", 1)]
    assert "ann_date IS NOT NULL" in shared
    assert "ann_date <= :as_of_date" in shared


def test_qc2_validation_mixin_fwd_returns_use_adjusted_close():
    source = Path("src/repositories/timescale_historical_validation_mixin.py").read_text(encoding="utf-8")

    # raw-close fwd_return 禁用 = 安全边界(保留)。复权口径的**正向值等价**已迁到 daily_returns 窗 EXP(Σret)−1
    # (validation_rows window 重写):值等价(== adj_close ratio、≤1e-9)见
    # test_validation_rows_window::test_window_return_equals_price_ratio_within_1e9。
    # 原 (qf.adj_close-q0.adj_close)/q0.adj_close + q.close*adj_factor 的 LATERAL 串已被 window 替换 → 删过时正向源串。
    assert "(qf.close - q0.close) / q0.close AS fwd_return" not in source


def test_qc2_recommendation_return_uses_same_adjusted_series(monkeypatch):
    monkeypatch.setattr(
        recommendation_service,
        "load_adjusted_quotes",
        lambda ts_code, limit=800, mode="qfq": {
            "rows": [
                {"trade_date": date(2026, 6, 1), "close": 100.0, "close_adj": 50.0},
                {"trade_date": date(2026, 6, 10), "close": 60.0, "close_adj": 60.0},
            ]
        },
    )

    latest, reference = recommendation_service._recommendation_price_pair(
        ts_code="000001.SZ",
        recommended_at=date(2026, 6, 1),
        fallback_reference_price=100.0,
    )

    raw_return = (60.0 - 100.0) / 100.0
    adjusted_return = (latest - reference) / reference
    assert raw_return == -0.4
    assert adjusted_return == 0.2


def test_qc2_backtest_factor_and_recommendation_share_qfq_price_loading():
    backtest_source = Path("src/services/stock/backtest_service.py").read_text(encoding="utf-8")
    factor_source = Path("src/services/factor/factor_parts/context.py").read_text(encoding="utf-8")
    recommendation_source = Path("src/services/ops/recommendation_service.py").read_text(encoding="utf-8")

    assert 'load_adjusted_quotes(ts_code, limit=limit, mode="qfq")' in backtest_source
    assert 'load_adjusted_quotes(ts_code, limit=260, mode="qfq")' in factor_source
    assert 'load_adjusted_quotes(ts_code, limit=800, mode="qfq")' in recommendation_source


STYLE_FACTORS = (
    "size",
    "beta",
    "momentum",
    "residual_volatility",
    "nonlinear_size",
    "book_to_price",
    "liquidity",
    "earnings_yield",
    "growth",
    "leverage",
)


def _risk_exposures(industry: str, cap_bucket: int, member: int) -> dict[str, float]:
    return {
        factor: (
            (cap_bucket - 3) / 2
            if factor == "size"
            else (member - 1.5) / 2
            if factor == "beta"
            else (1.0 if industry == "银行" else -1.0)
            if factor == "momentum"
            else 0.05 * (idx + 1)
        )
        for idx, factor in enumerate(STYLE_FACTORS)
    }


def test_qc3_risk_model_neutralization_removes_factor_exposure_better_than_legacy_layering():
    rows = []
    for day_index, trade_date in enumerate(["2026-06-01", "2026-06-02", "2026-06-03"], start=1):
        for industry in ["银行", "电子"]:
            industry_offset = 0 if industry == "银行" else 100
            for cap_bucket in range(1, 6):
                for member in range(4):
                    risk_exposures = _risk_exposures(industry, cap_bucket, member)
                    rows.append(
                        {
                            "trade_date": trade_date,
                            "ts_code": f"{day_index}{industry_offset}{cap_bucket}{member:02d}.SZ",
                            "industry": industry,
                            "total_mv": industry_offset + cap_bucket * 1000 + member * 10,
                            "risk_exposures": risk_exposures,
                            "signal": cap_bucket * 10 + member * 0.1 + risk_exposures["beta"] * 3.0,
                            "fwd_return": cap_bucket * 0.01 + day_index * 0.001,
                        }
                    )

    daily, summary, coverage = factor_service._summarize_validation_detail(
        factor="pe_ttm",
        cleaned=rows,
        quantiles=5,
        min_samples_per_date=20,
    )

    assert len(daily) == 3
    assert summary["raw_mean_rank_ic"] > 0.95
    assert coverage["neutralization"]["method"] == "winsorize_1_99_zscore_then_cap_weighted_risk_model_exposure_regression"
    assert coverage["neutralization"]["preset"] == "full"
    assert coverage["neutralization"]["retained_style_factors"] == []
    assert coverage["neutralization"]["neutralized_samples"] == 120
    assert coverage["neutralization"]["market_excess_return"] == "fwd_return_minus_same_day_market_mean"
    assert coverage["neutralization"]["residual_exposure_check"]["risk_selected_max_abs"] == 0.0
    assert coverage["neutralization"]["residual_exposure_check"]["legacy_max_abs"] > 0.01
    assert (
        coverage["neutralization"]["residual_exposure_check"]["risk_selected_max_abs"]
        < coverage["neutralization"]["residual_exposure_check"]["legacy_max_abs"] / 1_000_000
    )


def _risk_preset_rows() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for industry in ["银行", "电子"]:
        industry_offset = 0 if industry == "银行" else 100
        for cap_bucket in range(1, 6):
            size = (cap_bucket - 3) / 2
            for member in range(5):
                beta = (member - 2) / 2
                reward_growth = ((cap_bucket * (member + 1)) % 7 - 3) / 3
                reward_value = (member - 2) * 0.35 + (0.2 if industry == "银行" else -0.1)
                risk_exposures = {
                    "size": size,
                    "nonlinear_size": size * size,
                    "beta": beta,
                    "residual_volatility": ((cap_bucket + member) % 5 - 2) / 2,
                    "liquidity": (cap_bucket - member) / 5,
                    "leverage": (member % 3 - 1) / 2,
                    "momentum": (cap_bucket * 0.2) + (member * 0.05),
                    "book_to_price": reward_value,
                    "earnings_yield": reward_value * 0.7 + reward_growth * 0.1,
                    "growth": reward_growth,
                }
                signal = 1.7 * reward_growth + 0.9 * reward_value + 0.2 * beta
                rows.append(
                    {
                        "trade_date": "2026-06-01",
                        "ts_code": f"{industry_offset}{cap_bucket}{member:02d}.SZ",
                        "industry": industry,
                        "total_mv": 1000 + industry_offset + cap_bucket * 100 + member * 10,
                        "risk_exposures": risk_exposures,
                        "signal": signal,
                        "fwd_return": 0.01 * reward_growth + 0.001 * cap_bucket,
                    }
                )
    return rows


def test_qc3_risk_preset_neutralizes_selected_factors_but_keeps_reward_exposure() -> None:
    daily, _summary, coverage = factor_service._summarize_validation_detail(
        factor="pe_ttm",
        cleaned=_risk_preset_rows(),
        quantiles=5,
        min_samples_per_date=20,
        neutralize_preset="risk",
    )

    retained = set(coverage["neutralization"]["retained_style_factors"])
    assert coverage["neutralization"]["preset"] == "risk"
    assert coverage["neutralization"]["always_included"] == ["country", "industry"]
    assert {"book_to_price", "earnings_yield", "growth"}.issubset(retained)
    assert "momentum" not in retained
    assert "momentum" in coverage["neutralization"]["selected_style_factors"]
    assert coverage["neutralization"]["residual_exposure_check"]["risk_selected_max_abs"] == 0.0
    assert coverage["neutralization"]["residual_exposure_check"]["risk_retained_max_abs"] > 0.01
    assert daily[0]["neutralization_diagnostics"]["risk_selected_residual_max_abs_exposure"] == 0.0
    assert daily[0]["neutralization_diagnostics"]["risk_retained_residual_max_abs_exposure"] > 0.01


def test_qc3_validation_rows_project_industry_and_market_cap():
    source = Path(timescale_historical_validation_mixin.__file__).read_text(encoding="utf-8")

    validation_source = source[source.index("def validation_rows") : source.index("def validation_daily_stats")]
    assert "m.industry" in validation_source
    assert "db.total_mv" in validation_source or "total_mv" in validation_source
    assert "LEFT JOIN stock_metadata m" in validation_source


def test_qc3_runtime_declares_risk_model_neutralization_supersession():
    source = Path("src/services/factor/factor_parts/validation.py").read_text(encoding="utf-8")

    assert '"supersedes": "QC-3 industry_x_market_cap_5bin_cell_zscore"' in source
    assert '"method": "winsorize_1_99_zscore_then_cap_weighted_risk_model_exposure_regression"' in source
    assert '"market_excess_return": "fwd_return_minus_same_day_market_mean"' in source
    assert '"missing_exposure_policy": "exclude_from_neutralized_ranking_and_mark_missing; do not keep raw signal or fill defaults"' in source


def test_qc4_tradable_status_filters_and_limit_flags():
    as_of = date(2026, 6, 17)
    base = {
        "ts_code": "000001.SZ",
        "as_of_date": as_of,
        "trade_date": as_of,
        "name": "平安银行",
        "status": "L",
        "list_date": date(1991, 4, 3),
        "avg_amount": 10000,
        "pct_chg": 3.0,
    }

    tradable = tradable_universe_service.evaluate_tradable_status(base)
    st_stock = tradable_universe_service.evaluate_tradable_status(
        {**base, "ts_code": "000002.SZ", "name": "*ST测试"}
    )
    recent = tradable_universe_service.evaluate_tradable_status(
        {**base, "ts_code": "000003.SZ", "name": "次新", "list_date": date(2026, 6, 1)}
    )
    suspended = tradable_universe_service.evaluate_tradable_status(
        {**base, "ts_code": "000004.SZ", "trade_date": date(2026, 6, 16)}
    )
    low_adv = tradable_universe_service.evaluate_tradable_status(
        {**base, "ts_code": "000005.SZ", "avg_amount": 0.1}
    )
    limit_up = tradable_universe_service.evaluate_tradable_status(
        {**base, "ts_code": "000006.SZ", "pct_chg": 9.9}
    )
    limit_down = tradable_universe_service.evaluate_tradable_status(
        {**base, "ts_code": "000007.SZ", "pct_chg": -9.9}
    )

    assert tradable["is_tradable"] is True
    assert st_stock["is_tradable"] is False and "st_stock" in st_stock["reasons"]
    assert recent["is_tradable"] is False and "recent_ipo" in recent["reasons"]
    assert suspended["is_tradable"] is False and "suspended_or_no_quote" in suspended["reasons"]
    assert low_adv["is_tradable"] is False and "low_adv" in low_adv["reasons"]
    assert limit_up["is_tradable"] is True and limit_up["can_enter"] is False
    assert limit_down["is_tradable"] is True and limit_down["can_exit"] is False


def test_qc4_filter_tradable_codes_reports_before_after(monkeypatch):
    rows = [
        {"ts_code": "000001.SZ", "is_tradable": True, "can_enter": True},
        {"ts_code": "000002.SZ", "is_tradable": False, "can_enter": False, "reasons": ["st_stock"]},
        {"ts_code": "000003.SZ", "is_tradable": True, "can_enter": False, "reasons": ["limit_up"]},
    ]
    monkeypatch.setattr(tradable_universe_service, "tradable_statuses", lambda ts_codes, as_of_date=None: rows)

    result = tradable_universe_service.filter_tradable_codes(["000001.SZ", "000002.SZ", "000003.SZ"])

    assert result["before_count"] == 3
    assert result["after_count"] == 1
    assert result["filtered_count"] == 2
    assert result["ts_codes"] == ["000001.SZ"]


def test_qc4_position_suggestion_does_not_add_untradable_entry(monkeypatch):
    monkeypatch.setattr(
        position_sizing_service,
        "tradable_snapshot",
        lambda ts_code: {"ts_code": ts_code, "is_tradable": True, "can_enter": False, "can_exit": True, "reasons": ["limit_up"]},
    )
    exposure = {
        "account_id": 1,
        "market_regime": {"market_phase": "bull"},
        "confidence": {"score": 90},
        "factor_budget": {},
        "stress_tests": {},
        "industry_exposure": [{"industry": "银行", "weight": 0.1}],
        "position_factor_details": [
            {
                "ts_code": "000001.SZ",
                "stock_name": "平安银行",
                "industry": "银行",
                "weight": 0.05,
                "composite_score": 95,
                "scores": {"quality": 80, "momentum": 80, "event": 50, "valuation": 50},
            }
        ],
    }

    result = position_sizing_service.generate_position_suggestions(exposure=exposure)

    row = result["suggestions"][0]
    assert row["action"] == "WATCH"
    assert row["target_weight_high"] <= row["current_weight"]
    assert row["tradable_universe"]["can_enter"] is False


def test_qc4_recommendation_rejects_non_executable_buy(monkeypatch):
    monkeypatch.setattr(
        recommendation_service,
        "tradable_snapshot",
        lambda ts_code: {"ts_code": ts_code, "is_tradable": True, "can_enter": False, "can_exit": True, "reasons": ["limit_up"]},
    )

    try:
        recommendation_service._ensure_recommendation_executable(ts_code="000001.SZ", action="BUY")
    except ValueError as exc:
        assert "not executable" in str(exc)
    else:
        raise AssertionError("BUY should be rejected when can_enter is false")


def test_qc4_quant_backtest_filters_untradable_symbols(monkeypatch):
    monkeypatch.setattr(
        quant_backtest_service,
        "filter_tradable_codes",
        lambda ts_codes, as_of_date=None, require_entry=True: {
            "as_of_date": str(as_of_date),
            "before_count": len(ts_codes),
            "after_count": 1,
            "filtered_count": len(ts_codes) - 1,
            "ts_codes": ["000001.SZ"],
            "statuses": [],
        },
    )
    monkeypatch.setattr(
        quant_backtest_service,
        "load_market_rows",
        lambda **kwargs: [
            {
                "ts_code": "000001.SZ",
                "trade_date": date(2026, 1, 1),
                "open": 10,
                "high": 10,
                "low": 10,
                "close": 10,
                "volume": 100,
                "amount": 1000,
            }
            for _ in range(30)
        ],
    )

    request = quant_backtest_service._backtest_payload(
        {"ts_codes": ["000001.SZ", "000002.SZ"], "start_date": "2026-01-01", "end_date": "2026-02-01"}
    )
    filtered = quant_backtest_service._tradable_filter_for_backtest(request["ts_codes"], as_of_date=request["end_date"])

    assert filtered["before_count"] == 2
    assert filtered["after_count"] == 1
    assert filtered["ts_codes"] == ["000001.SZ"]


def test_qc5_backtest_execution_constraints_reduce_optimistic_return():
    closes = [10.0, 11.0, 12.0, 13.0]
    dates = ["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04"]
    decisions = [1, 1, 0, 0]
    old_ideal_equity = 12.0 / 10.0

    constrained = backtest_service._run(
        "000001.SZ",
        decisions,
        closes,
        dates,
        limit_up=[False, True, False, False],
        limit_down=[False, False, False, False],
    )

    assert constrained["execution"]["blocked_orders"]["limit_up_buy"] == 1
    assert constrained["summary"]["final_equity"] < old_ideal_equity
    assert constrained["execution"]["transaction_cost"] > 0
    assert constrained["trades"][0]["action"] == "BUY"
    assert constrained["trades"][0]["date"] == "2026-01-03"


def test_qc5_quant_backtest_state_machine_records_costs_and_limit_blocks():
    idx = pd.date_range("2026-01-01", periods=5, freq="D")
    close = pd.DataFrame({"000001.SZ": [10.0, 11.0, 12.0, 13.0, 14.0]}, index=idx)
    signal = pd.DataFrame({"000001.SZ": [1.0, 1.0, 0.0, 0.0, 0.0]}, index=idx)
    limit_up = pd.DataFrame({"000001.SZ": [False, True, False, False, False]}, index=idx)
    limit_down = pd.DataFrame({"000001.SZ": [False, False, False, False, False]}, index=idx)

    equity, trades, execution = quant_backtest_service._simulate_a_share_execution(
        signal=signal,
        close=close,
        limit_up=limit_up,
        limit_down=limit_down,
        initial_capital=1_000_000.0,
    )

    assert execution["t_plus_one"] is True
    assert execution["blocked_orders"]["limit_up_buy"] == 1
    assert execution["transaction_cost"] > 0
    assert trades[0].entry_time == idx[2]
    assert trades[0].exit_time > trades[0].entry_time
    assert equity.iloc[-1] < 1_000_000.0 * (14.0 / 10.0)


def test_qc6_recommendation_uses_due_trade_date_not_latest_price(monkeypatch):
    monkeypatch.setattr(
        recommendation_service,
        "load_adjusted_quotes",
        lambda ts_code, limit=800, mode="qfq": {
            "rows": [
                {"trade_date": date(2026, 6, 1), "close_adj": 100.0},
                {"trade_date": date(2026, 6, 12), "close_adj": 110.0},
                {"trade_date": date(2026, 6, 30), "close_adj": 130.0},
            ]
        },
    )

    evidence = recommendation_service._recommendation_return_evidence(
        ts_code="000001.SZ",
        recommended_at=date(2026, 6, 1),
        horizon_days=10,
        fallback_reference_price=100.0,
    )

    old_latest_return = (130.0 - 100.0) / 100.0
    assert evidence["due_trade_date"] == date(2026, 6, 12)
    assert evidence["due_return"] == 0.1
    assert evidence["floating_return"] == 0.3
    assert evidence["due_return"] != old_latest_return


def test_qc6_not_due_recommendation_is_floating_only(monkeypatch):
    monkeypatch.setattr(
        recommendation_service,
        "load_adjusted_quotes",
        lambda ts_code, limit=800, mode="qfq": {
            "rows": [
                {"trade_date": date(2026, 6, 1), "close_adj": 100.0},
                {"trade_date": date(2026, 6, 5), "close_adj": 103.0},
            ]
        },
    )

    evidence = recommendation_service._recommendation_return_evidence(
        ts_code="000001.SZ",
        recommended_at=date(2026, 6, 1),
        horizon_days=10,
        fallback_reference_price=100.0,
    )

    assert evidence["is_due"] is False
    assert evidence["due_return"] is None
    assert evidence["floating_return"] == 0.03
