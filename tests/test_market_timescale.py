from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import text

import src.services.market.market_data_service as market_data_service
from src.infrastructure.postgres import postgres_health, session_scope
from src.repositories.timescale_store import TimescaleAnalyticsStore, TimescaleHistoricalStore
from src.services.stock.analytics_service import analyze_valuation_percentile
from src.services.stock.analytics_service import analyze_industry_comparison
from src.services.stock.backtest_service import backtest_ma_cross
from src.services.factor.factor_service import compute_factor_snapshot, validate_factor
from src.services.market.market_regime_service import compute_market_regime
from src.services.market.price_adjustment_service import load_adjusted_quotes
from src.services.ops.recommendation_service import evaluate_recommendations, record_recommendation
from src.services.stock.technical_service import compute_indicators
from src.services.account.valuation_service import analyze_valuation
from src.workflows.premarket_workflow import fetch_market_data_node


class _FakeTushareClient:
    def get_daily_quotes(self, *, ts_code: str, start_date: date | None = None, end_date: date | None = None):
        return [
            {
                "ts_code": ts_code,
                "trade_date": "20260601",
                "open": "10.00",
                "high": "10.80",
                "low": "9.90",
                "close": "10.50",
                "pre_close": "10.00",
                "change": "0.50",
                "pct_chg": "5.00",
                "vol": "12345.00",
                "amount": "98765.00",
            }
        ]

    def get_daily_basic(self, *, ts_code: str, start_date: date | None = None, end_date: date | None = None):
        return [
            {
                "ts_code": ts_code,
                "trade_date": "20260601",
                "close": "10.50",
                "turnover_rate": "1.25",
                "turnover_rate_f": "1.50",
                "volume_ratio": "1.10",
                "pe": "12.30",
                "pe_ttm": "11.80",
                "pb": "1.40",
                "ps": "2.10",
                "ps_ttm": "2.00",
                "dv_ratio": "0.80",
                "dv_ttm": "0.90",
                "total_share": "100000.00",
                "float_share": "80000.00",
                "free_share": "60000.00",
                "total_mv": "1050000.00",
                "circ_mv": "840000.00",
            }
        ]

    def get_adj_factor(self, *, ts_code: str, start_date: date | None = None, end_date: date | None = None):
        return [{"ts_code": ts_code, "trade_date": "20260601", "adj_factor": "1.23456789"}]

    def get_financial_indicator(self, *, ts_code: str, start_date: date | None = None, end_date: date | None = None):
        return [
            {
                "ts_code": ts_code,
                "end_date": "20251231",
                "ann_date": "20260331",
                "report_type": "1",
                "roe": "12.34",
                "grossprofit_margin": "31.50",
                "netprofit_margin": "8.80",
                "debt_to_assets": "45.60",
                "current_ratio": "1.25",
                "quick_ratio": "0.90",
                "eps": "0.66",
                "bps": "5.20",
                "ocfps": "0.88",
            }
        ]

    def get_income(self, *, ts_code: str, start_date: date | None = None, end_date: date | None = None):
        return [
            {
                "ts_code": ts_code,
                "end_date": "20251231",
                "ann_date": "20260331",
                "report_type": "1",
                "total_revenue": "100000000.00",
                "revenue": "98000000.00",
                "operate_profit": "12000000.00",
                "total_profit": "11000000.00",
                "n_income": "9000000.00",
                "n_income_attr_p": "8600000.00",
            }
        ]

    def get_balance_sheet(self, *, ts_code: str, start_date: date | None = None, end_date: date | None = None):
        return [
            {
                "ts_code": ts_code,
                "end_date": "20251231",
                "ann_date": "20260331",
                "report_type": "1",
                "total_assets": "300000000.00",
                "total_liab": "120000000.00",
                "total_hldr_eqy_inc_min_int": "180000000.00",
                "money_cap": "50000000.00",
                "accounts_receiv": "20000000.00",
                "inventories": "10000000.00",
            }
        ]

    def get_cashflow(self, *, ts_code: str, start_date: date | None = None, end_date: date | None = None):
        return [
            {
                "ts_code": ts_code,
                "end_date": "20251231",
                "ann_date": "20260331",
                "report_type": "1",
                "n_cashflow_act": "15000000.00",
                "n_cashflow_inv_act": "-7000000.00",
                "n_cash_flows_fnc_act": "3000000.00",
                "c_fr_sale_sg": "85000000.00",
                "free_cashflow": "8000000.00",
            }
        ]


def test_sync_daily_quotes_writes_timescale_and_reads_timescale(monkeypatch) -> None:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    ts_code = "998001.SZ"
    monkeypatch.setattr(market_data_service.config_service, "make_system_tushare_client", lambda *a, **k: _FakeTushareClient())
    try:
        result = market_data_service.sync_daily_quotes(ts_code=ts_code, start_date=date(2026, 6, 1), end_date=date(2026, 6, 1))
        listed = market_data_service.list_daily_quotes(ts_code, limit=1)
        latest = market_data_service.latest_trade_date(ts_code, "daily_quotes")
        with session_scope() as session:
            pg_count = int(
                session.execute(
                    text("SELECT COUNT(*) FROM ts_daily_quotes WHERE ts_code = :ts_code"),
                    {"ts_code": ts_code},
                ).scalar_one()
            )

        assert result["synced"] == 1
        assert result["timescale_synced"] == 1
        assert "duckdb_compat_written" not in result
        assert pg_count == 1
        assert latest == date(2026, 6, 1)
        assert listed[0]["ts_code"] == ts_code
        assert str(listed[0]["close"]) in {"10.5000", "10.5"}
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM ts_daily_quotes WHERE ts_code = :ts_code"), {"ts_code": ts_code})


def test_sync_daily_basic_and_adj_factor_write_timescale(monkeypatch) -> None:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    ts_code = "998002.SZ"
    monkeypatch.setattr(market_data_service.config_service, "make_system_tushare_client", lambda *a, **k: _FakeTushareClient())
    try:
        basic_result = market_data_service.sync_daily_basic(ts_code=ts_code, start_date=date(2026, 6, 1), end_date=date(2026, 6, 1))
        adj_result = market_data_service.sync_adj_factor(ts_code=ts_code, start_date=date(2026, 6, 1), end_date=date(2026, 6, 1))
        daily_basic = market_data_service.list_daily_basic(ts_code, limit=1)
        adj_factors = market_data_service.list_adj_factors(ts_code, limit=1)
        latest_basic = market_data_service.latest_trade_date(ts_code, "daily_basic")
        latest_adj = market_data_service.latest_trade_date(ts_code, "adj_factors")
        with session_scope() as session:
            basic_count = int(
                session.execute(
                    text("SELECT COUNT(*) FROM ts_daily_basic WHERE ts_code = :ts_code"),
                    {"ts_code": ts_code},
                ).scalar_one()
            )
            adj_count = int(
                session.execute(
                    text("SELECT COUNT(*) FROM ts_adj_factors WHERE ts_code = :ts_code"),
                    {"ts_code": ts_code},
                ).scalar_one()
            )

        assert basic_result["timescale_synced"] == 1
        assert adj_result["timescale_synced"] == 1
        assert "duckdb_compat_written" not in basic_result
        assert "duckdb_compat_written" not in adj_result
        assert basic_count == 1
        assert adj_count == 1
        assert latest_basic == date(2026, 6, 1)
        assert latest_adj == date(2026, 6, 1)
        assert str(daily_basic[0]["pe_ttm"]) in {"11.80000000", "11.8"}
        assert str(adj_factors[0]["adj_factor"]) in {"1.23456789", "1.23456789"}
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM ts_daily_basic WHERE ts_code = :ts_code"), {"ts_code": ts_code})
            session.execute(text("DELETE FROM ts_adj_factors WHERE ts_code = :ts_code"), {"ts_code": ts_code})


def test_sync_fundamentals_write_postgres(monkeypatch) -> None:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    from src.services.fundamental import fundamental_service

    ts_code = "998010.SZ"
    monkeypatch.setattr(market_data_service.config_service, "make_system_tushare_client", lambda *a, **k: _FakeTushareClient())
    try:
        indicator_result = market_data_service.sync_financial_indicator(
            ts_code=ts_code,
            start_date=date(2025, 1, 1),
            end_date=date(2025, 12, 31),
        )
        income_result = fundamental_service.sync_income(ts_code=ts_code)
        balance_result = fundamental_service.sync_balance_sheet(ts_code=ts_code)
        cashflow_result = fundamental_service.sync_cashflow(ts_code=ts_code)

        indicators = market_data_service.list_financial_indicators(ts_code, limit=1)
        incomes = fundamental_service.list_income(ts_code, limit=1)
        balances = fundamental_service.list_balance_sheet(ts_code, limit=1)
        cashflows = fundamental_service.list_cashflow(ts_code, limit=1)
        cache = fundamental_service.cache_status(ts_code)

        assert indicator_result["postgres_synced"] == 1
        assert income_result["postgres_synced"] == 1
        assert balance_result["postgres_synced"] == 1
        assert cashflow_result["postgres_synced"] == 1
        assert str(indicators[0]["roe"]) in {"12.34000000", "12.34"}
        assert str(incomes[0]["n_income_attr_p"]) in {"8600000.0000", "8600000.00"}
        assert str(balances[0]["total_assets"]) in {"300000000.0000", "300000000.00"}
        assert str(cashflows[0]["free_cashflow"]) in {"8000000.0000", "8000000.00"}
        assert cache["tables"]["financial_indicators"]["latest"] == "2025-12-31"
        assert cache["tables"]["income_statements"]["latest"] == "2025-12-31"
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM financial_indicators WHERE ts_code = :ts_code"), {"ts_code": ts_code})
            session.execute(text("DELETE FROM income_statements WHERE ts_code = :ts_code"), {"ts_code": ts_code})
            session.execute(text("DELETE FROM balance_sheets WHERE ts_code = :ts_code"), {"ts_code": ts_code})
            session.execute(text("DELETE FROM cashflow_statements WHERE ts_code = :ts_code"), {"ts_code": ts_code})


def test_market_consumers_read_timescale_authoritative_rows(monkeypatch) -> None:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    ts_code = "998003.SZ"
    monkeypatch.setattr(market_data_service.config_service, "make_system_tushare_client", lambda *a, **k: _FakeTushareClient())
    try:
        market_data_service.sync_daily_quotes(ts_code=ts_code, start_date=date(2026, 6, 1), end_date=date(2026, 6, 1))
        market_data_service.sync_daily_basic(ts_code=ts_code, start_date=date(2026, 6, 1), end_date=date(2026, 6, 1))
        market_data_service.sync_adj_factor(ts_code=ts_code, start_date=date(2026, 6, 1), end_date=date(2026, 6, 1))

        adjusted = load_adjusted_quotes(ts_code, limit=5, mode="qfq")
        valuation = analyze_valuation(ts_code)
        percentile = analyze_valuation_percentile(ts_code, window_days=5)
        indicators = compute_indicators(ts_code, limit=5)
        premarket_state = fetch_market_data_node({"holding_ts_codes": [ts_code]})
        recommendation = record_recommendation(
            ts_code=ts_code,
            action="BUY",
            rationale="test",
            reference_price=10,
            horizon_days=0,
        )
        evaluated = evaluate_recommendations(only_due=False)

        assert adjusted["source"] == "market_data_timescale_first"
        assert adjusted["samples"] == 1
        assert adjusted["adj_factor_samples"] == 1
        assert adjusted["adjusted"] is True
        assert valuation["pe_ttm"] == pytest.approx(11.8)
        assert percentile["samples"] == 1
        assert percentile["percentiles"]["pe_ttm"]["current"] == pytest.approx(11.8)
        assert indicators["samples"] == 1
        assert premarket_state["latest_quotes"][ts_code]["close"] == pytest.approx(10.5)
        assert evaluated["evaluated_count"] >= 1
        assert any(row.get("id") == recommendation["id"] and row.get("status") == "SUCCESS" for row in evaluated["details"])
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM ts_daily_quotes WHERE ts_code = :ts_code"), {"ts_code": ts_code})
            session.execute(text("DELETE FROM ts_daily_basic WHERE ts_code = :ts_code"), {"ts_code": ts_code})
            session.execute(text("DELETE FROM ts_adj_factors WHERE ts_code = :ts_code"), {"ts_code": ts_code})
            session.execute(text("DELETE FROM system_recommendations WHERE ts_code = :ts_code"), {"ts_code": ts_code})


@pytest.mark.integration
def test_cross_section_market_consumers_read_timescale_authoritative_rows() -> None:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    store = TimescaleHistoricalStore()
    codes = ["998101.SZ", "998102.SZ", "998103.SZ"]
    try:
        with session_scope() as session:
            for index, ts_code in enumerate(codes, start=1):
                session.execute(
                    text(
                        """
                        INSERT INTO stock_metadata (ts_code, symbol, name, industry, status)
                        VALUES (:ts_code, :symbol, :name, '测试设备', 'L')
                        ON CONFLICT (ts_code) DO UPDATE SET
                            name = EXCLUDED.name,
                            industry = EXCLUDED.industry,
                            status = EXCLUDED.status
                        """
                    ),
                    {"ts_code": ts_code, "symbol": ts_code[:6], "name": f"测试股票{index}"},
                )
        quote_rows = []
        basic_rows = []
        adj_rows = []
        for day in range(65):
            trade_date = date(2026, 4, 1).replace(day=1)
            trade_date = date.fromordinal(trade_date.toordinal() + day)
            for index, ts_code in enumerate(codes, start=1):
                close = 10 + index + day * (0.05 * index)
                quote_rows.append(
                    {
                        "ts_code": ts_code,
                        "trade_date": trade_date,
                        "open": close - 0.1,
                        "high": close + 0.2,
                        "low": close - 0.2,
                        "close": close,
                        "pre_close": close - 0.05,
                        "pct_chg": 0.3 * index,
                        "vol": 1000 + index * 10,
                        "amount": 10000 + index * 100,
                    }
                )
                basic_rows.append(
                    {
                        "ts_code": ts_code,
                        "trade_date": trade_date,
                        "close": close,
                        "turnover_rate": 1 + index * 0.1,
                        "volume_ratio": 1 + index * 0.05,
                        "pe_ttm": 10 + index,
                        "pb": 1 + index * 0.1,
                        "ps_ttm": 2 + index * 0.1,
                        "dv_ttm": 0.5 + index * 0.1,
                        "total_mv": 100000 + index * 1000,
                    }
                )
                adj_rows.append({"ts_code": ts_code, "trade_date": trade_date, "adj_factor": 1 + day * 0.001})
        store.upsert_daily_quotes(quote_rows, ingest_batch_id="test-cross-section")
        store.upsert_daily_basic(basic_rows, ingest_batch_id="test-cross-section")
        store.upsert_adj_factors(adj_rows, ingest_batch_id="test-cross-section")

        factor = validate_factor(factor="pe_ttm", horizon_days=1, window_days=120, min_samples_per_date=2, sample_limit=1000)
        comparison = analyze_industry_comparison(codes[0], top=5)
        regime = compute_market_regime()
        backtest = backtest_ma_cross(codes[0], fast=2, slow=3, limit=20)
        factor_snapshot = compute_factor_snapshot(codes[0])
        analytics_store = TimescaleAnalyticsStore()
        factor_rows = analytics_store.list_factor_snapshots(ts_code=codes[0], limit=30)
        backtest_runs = analytics_store.list_backtest_runs(ts_code=codes[0], strategy="ma_cross", limit=5)
        backtest_points = analytics_store.list_backtest_equity_points(run_id=backtest["run_id"], limit=50)

        assert factor["samples"] > 0
        assert factor["dates"] > 0
        assert comparison["industry"] == "测试设备"
        assert comparison["peers"]
        inserted_latest = date.fromordinal(date(2026, 4, 1).toordinal() + 64).isoformat()
        assert regime["latest_trade_date"] >= inserted_latest
        assert regime["signals"]["market_return_20d"]["samples"] >= 3
        assert regime["signals"]["style_spreads"]["samples"] >= 3
        assert backtest["summary"]["samples"] == 20
        assert backtest["timescale_synced"]["runs"] == 1
        assert backtest["timescale_synced"]["equity_points"] == 20
        assert any(row["run_id"] == backtest["run_id"] for row in backtest_runs)
        assert len(backtest_points) == 20
        assert factor_snapshot["timescale_synced"] >= 1
        assert any(row["factor_name"] == "composite_score" for row in factor_rows)
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM ts_backtest_equity_points WHERE ts_code = ANY(:codes)"), {"codes": codes})
            session.execute(text("DELETE FROM ts_backtest_runs WHERE ts_code = ANY(:codes)"), {"codes": codes})
            session.execute(text("DELETE FROM ts_factor_snapshots WHERE ts_code = ANY(:codes)"), {"codes": codes})
            session.execute(text("DELETE FROM ts_daily_quotes WHERE ts_code = ANY(:codes)"), {"codes": codes})
            session.execute(text("DELETE FROM ts_daily_basic WHERE ts_code = ANY(:codes)"), {"codes": codes})
            session.execute(text("DELETE FROM ts_adj_factors WHERE ts_code = ANY(:codes)"), {"codes": codes})
            session.execute(text("DELETE FROM stock_metadata WHERE ts_code = ANY(:codes)"), {"codes": codes})
