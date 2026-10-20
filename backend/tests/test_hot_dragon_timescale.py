from __future__ import annotations

import json
from datetime import date
from types import SimpleNamespace

import pytest
from sqlalchemy import text

import src.services.market.dragon_tiger_market_service as dragon_service
import src.services.providers.ths_hot_service as hot_service
from src.infrastructure.postgres import postgres_health, session_scope
from src.repositories.timescale_store import TimescaleHistoricalStore
from src.services.market.dragon_tiger_market_service import fetch_dragon_tiger
from src.services.providers.ths_hot_service import fetch_hot_stocks


pytestmark = pytest.mark.slow


@pytest.fixture(autouse=True)
def _bypass_shared_live_cache(monkeypatch):
    monkeypatch.setattr(
        hot_service,
        "load_live_success",
        lambda _key, producer, **_kwargs: SimpleNamespace(value=producer(), hit=False),
    )


def test_ths_hot_writes_timescale_and_reads_cache(monkeypatch) -> None:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    ts_code = "998301.SZ"
    payload = {
        "status_code": 0,
        "data": {
            "stock_list": [
                {
                    "market": 33,
                    "code": "998301",
                    "name": "测试热榜",
                    "rate": "12345.6",
                    "rise_and_fall": 8.8,
                    "hot_rank_chg": 2,
                    "order": 1,
                    "tag": {"concept_tag": ["测试概念"], "popularity_tag": "持续上榜"},
                    "analyse_title": "测试原因",
                    "analyse": "测试正文",
                }
            ]
        },
    }

    def _fake_http_get(url: str, *, timeout: int = 8) -> bytes:
        return json.dumps(payload, ensure_ascii=False).encode("utf-8")

    monkeypatch.setattr(hot_service, "_http_get", _fake_http_get)
    try:
        live = fetch_hot_stocks(hot_type="day", list_type="normal", limit=5)
        cached = TimescaleHistoricalStore().list_ths_hot_stocks(hot_type="day", list_type="normal", limit=5)

        assert live[0]["ts_code"] == ts_code
        assert live[0]["concept_tags"] == ["测试概念"]
        assert any(row["ts_code"] == ts_code for row in cached)

        def _explode_http_get(*args, **kwargs):
            raise AssertionError("cache should avoid upstream call")

        monkeypatch.setattr(hot_service, "_http_get", _explode_http_get)
        from_cache = fetch_hot_stocks(hot_type="day", list_type="normal", limit=5, prefer_cache=True)

        assert from_cache[0]["ts_code"] == ts_code
        assert from_cache[0]["cached"] is True
        assert from_cache[0]["source_quality"] == "timescale_cache"
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM ts_ths_hot_stocks WHERE ts_code = :ts_code"), {"ts_code": ts_code})


def test_dragon_tiger_writes_timescale_and_reads_cache(monkeypatch) -> None:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    ts_code = "998302.SZ"

    def _fake_datacenter(*args, **kwargs):
        return {
            "result": {
                "data": [
                    {
                        "SECUCODE": ts_code,
                        "SECURITY_NAME_ABBR": "测试龙虎",
                        "TRADE_DATE": "2026-06-01 00:00:00",
                        "CLOSE_PRICE": "10.50",
                        "CHANGE_RATE": "6.5",
                        "BILLBOARD_NET_AMT": "88000000",
                        "BILLBOARD_BUY_AMT": "120000000",
                        "BILLBOARD_SELL_AMT": "32000000",
                        "TURNOVERRATE": "18.5",
                        "EXPLANATION": "日涨幅偏离值达到7%的前5只证券",
                    }
                ]
            }
        }

    monkeypatch.setattr(dragon_service, "eastmoney_datacenter", _fake_datacenter)
    try:
        live = fetch_dragon_tiger(days_back=30, page_size=5)
        cached = TimescaleHistoricalStore().list_dragon_tiger_details(
            start=date(2026, 6, 1),
            end=date(2026, 6, 1),
            limit=5,
        )

        assert live["items"][0]["ts_code"] == ts_code
        assert live["timescale_synced"] == 1
        assert cached[0]["ts_code"] == ts_code

        def _explode_datacenter(*args, **kwargs):
            raise AssertionError("cache should avoid upstream call")

        monkeypatch.setattr(dragon_service, "eastmoney_datacenter", _explode_datacenter)
        from_cache = fetch_dragon_tiger(days_back=3000, page_size=5, prefer_cache=True)

        assert from_cache["items"][0]["ts_code"] == ts_code
        assert from_cache["cached"] is True
        assert from_cache["source_quality"] == "timescale_cache"
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM ts_dragon_tiger_details WHERE ts_code = :ts_code"), {"ts_code": ts_code})
