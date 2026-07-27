from datetime import date

import pytest
from sqlalchemy import text

import src.services.market.fund_flow_unified_service as service
from src.infrastructure.postgres import postgres_health, session_scope
from src.repositories.timescale_store import TimescaleHistoricalStore
from src.services.market.fund_flow_unified_service import fetch_historical_daily_fund_flow
from src.services.market.fund_flow_unified_service import fetch_realtime_fund_flow
from src.services.market.fund_flow_unified_service import normalize_eastmoney_point, normalize_tushare_moneyflow_row


def test_normalize_tushare_moneyflow_row_keeps_daily_buy_sell_fields():
    row = {
        "trade_date": "20260605",
        "buy_lg_amount": 100,
        "sell_lg_amount": 40,
        "buy_elg_amount": 30,
        "sell_elg_amount": 10,
        "net_mf_amount": 80,
    }

    out = normalize_tushare_moneyflow_row("000001.SZ", row)

    assert out["provider"] == "tushare"
    assert out["frequency"] == "daily"
    assert out["trade_date"] == "2026-06-05"
    assert out["main_net"] == 800_000
    assert out["buy_lg_amount"] == 1_000_000
    assert out["sell_elg_amount"] == 100_000
    assert out["source_quality"] == "primary"


def test_normalize_eastmoney_point_marks_realtime_frequency():
    row = {
        "time": "2026-06-05 10:30",
        "main_net": "-1200.5",
        "small_net": "100",
        "medium_net": "200",
        "big_net": "-800",
        "super_big_net": "-400.5",
    }

    out = normalize_eastmoney_point("000001.SZ", row, frequency="realtime_minute")

    assert out["provider"] == "eastmoney"
    assert out["frequency"] == "realtime_minute"
    assert out["trade_date"] == "2026-06-05"
    assert out["main_net"] == -1200.5
    assert out["big_net"] == -800
    assert out["source_quality"] == "realtime"


class _FakeTushareClient:
    def get_moneyflow(self, ts_code: str, start_date: date | None = None, end_date: date | None = None):
        return [
            {
                "ts_code": ts_code,
                "trade_date": "20260601",
                "buy_lg_amount": 100,
                "sell_lg_amount": 40,
                "buy_elg_amount": 30,
                "sell_elg_amount": 10,
                "net_mf_amount": 80,
            }
        ]


@pytest.mark.integration  # QA-1(B1):真库写测·经 TEST_DATABASE_URL 总闸跑
def test_historical_daily_fund_flow_writes_timescale(monkeypatch):
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    ts_code = "998201.SZ"
    monkeypatch.setattr(service.config_service, "make_system_tushare_client", lambda *a, **k: _FakeTushareClient())
    try:
        result = fetch_historical_daily_fund_flow(ts_code, start_date=date(2026, 6, 1), end_date=date(2026, 6, 1), limit=5)
        cached = TimescaleHistoricalStore().list_stock_fund_flows(ts_code=ts_code, limit=5)

        assert result["provider"] == "tushare"
        assert result["timescale_synced"] == 1
        assert cached
        assert str(cached[0]["trade_date"])[:10] == "2026-06-01"
        assert str(cached[0]["main_net"]) in {"800000.0000", "800000"}
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM ts_stock_fund_flows WHERE ts_code = :ts_code"), {"ts_code": ts_code})


@pytest.mark.integration  # QA-1(B1):真库写测·经 TEST_DATABASE_URL 总闸跑
def test_historical_daily_fund_flow_reads_timescale_cache(monkeypatch):
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    ts_code = "998202.SZ"
    point = normalize_tushare_moneyflow_row(
        ts_code,
        {
            "trade_date": "20260602",
            "buy_lg_amount": 120,
            "sell_lg_amount": 50,
            "buy_elg_amount": 40,
            "sell_elg_amount": 20,
            "net_mf_amount": 90,
        },
    )

    class _ExplodingTushareClient:
        def get_moneyflow(self, *args, **kwargs):
            raise AssertionError("cache should avoid upstream call")

    monkeypatch.setattr(service.config_service, "make_system_tushare_client", lambda *a, **k: _ExplodingTushareClient())
    try:
        TimescaleHistoricalStore().upsert_stock_fund_flows([point], ingest_batch_id="test-cache")
        result = fetch_historical_daily_fund_flow(ts_code, start_date=date(2026, 6, 2), end_date=date(2026, 6, 2), limit=5)

        assert result["cached"] is True
        assert result["provider"] == "tushare"
        assert result["latest"]["trade_date"] == "2026-06-02"
        assert result["summary"]["main_net_total"] == 900_000
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM ts_stock_fund_flows WHERE ts_code = :ts_code"), {"ts_code": ts_code})


@pytest.mark.integration  # QA-1(B1):真库写测·经 TEST_DATABASE_URL 总闸跑
def test_realtime_fund_flow_writes_minute_timescale(monkeypatch):
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    ts_code = "998203.SZ"

    def _fake_fetch_fund_flow(ts_code_arg: str, *, klt: int = 1, limit: int = 0):
        return {
            "ts_code": ts_code_arg.upper(),
            "name": "测试资金",
            "points": [
                {
                    "time": "2026-06-05 10:30",
                    "main_net": "1200.5",
                    "small_net": "100",
                    "medium_net": "200",
                    "big_net": "500",
                    "super_big_net": "400.5",
                }
            ],
        }

    monkeypatch.setattr(service, "fetch_fund_flow", _fake_fetch_fund_flow)
    try:
        result = fetch_realtime_fund_flow(ts_code, klt=1, limit=5)
        cached = TimescaleHistoricalStore().list_stock_fund_flow_minutes(ts_code=ts_code, klt=1, limit=5)

        assert result["frequency"] == "realtime_minute"
        assert result["timescale_synced"] == 1
        assert cached
        assert cached[0]["ts_code"] == ts_code
        assert str(cached[0]["main_net"]) in {"1200.5000", "1200.5"}
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM ts_stock_fund_flow_minutes WHERE ts_code = :ts_code"), {"ts_code": ts_code})


@pytest.mark.integration  # QA-1(B1):真库写测·经 TEST_DATABASE_URL 总闸跑
def test_realtime_fund_flow_reads_minute_cache_after_upstream_error(monkeypatch):
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    ts_code = "998204.SZ"
    point = normalize_eastmoney_point(
        ts_code,
        {
            "time": "2026-06-05 10:31",
            "main_net": "-888.5",
            "small_net": "100",
            "medium_net": "200",
            "big_net": "-600",
            "super_big_net": "-388.5",
        },
        frequency="realtime_minute",
    )

    def _explode_fetch_fund_flow(*args, **kwargs):
        raise RuntimeError("upstream unavailable")

    monkeypatch.setattr(service, "fetch_fund_flow", _explode_fetch_fund_flow)
    try:
        TimescaleHistoricalStore().upsert_stock_fund_flow_minutes([{**point, "klt": 1}], ingest_batch_id="test-minute-cache")
        result = fetch_realtime_fund_flow(ts_code, klt=1, limit=5)

        assert result["cached"] is True
        assert result["source_quality"] == "cached_after_upstream_error"
        assert result["latest"]["time"] == "2026-06-05 10:31"
        assert result["summary"]["main_net_total"] == -888.5
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM ts_stock_fund_flow_minutes WHERE ts_code = :ts_code"), {"ts_code": ts_code})
