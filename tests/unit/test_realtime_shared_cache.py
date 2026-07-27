"""B-P1-4 shared success cache: TTL hits, single-flight, and fallback separation."""
from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

import pytest

from src.infrastructure.cache import CacheRead, cache_key
from src.infrastructure import shared_live_cache
from src.services.market import dragon_tiger_market_service as fund_flow
from src.services.market import intraday_quote_service as intraday
from src.services.providers import tencent_quote_service as tencent
from src.services.providers import ths_hot_service as ths_hot

pytestmark = pytest.mark.unit


@dataclass
class _FakeLock:
    backend: "_LiveBackend"
    key: str
    owner: str
    acquired: bool
    degraded: bool = False

    def release(self) -> bool:
        if not self.acquired:
            return False
        with self.backend.mutex:
            if self.backend.locks.get(self.key) != self.owner:
                return False
            self.backend.locks.pop(self.key, None)
            return True


class _LiveBackend:
    def __init__(self) -> None:
        self.values: dict[str, Any] = {}
        self.ttls: dict[str, int] = {}
        self.locks: dict[str, str] = {}
        self.sequence = 0
        self.mutex = threading.RLock()

    def get_json(self, key: str) -> CacheRead:
        with self.mutex:
            if key not in self.values:
                return CacheRead(hit=False)
            return CacheRead(hit=True, value=json.loads(json.dumps(self.values[key])))

    def set_json(self, key: str, value: Any, *, ttl_seconds: int) -> bool:
        with self.mutex:
            self.values[key] = json.loads(json.dumps(value, default=str))
            self.ttls[key] = int(ttl_seconds)
        return True

    def acquire(self, _provider: str, scope: str, *, ttl_seconds: int, owner: str | None = None) -> _FakeLock:
        del ttl_seconds
        key = f"flight:{scope}"
        with self.mutex:
            self.sequence += 1
            candidate = owner or f"owner-{self.sequence}"
            if key in self.locks:
                return _FakeLock(self, key, candidate, acquired=False)
            self.locks[key] = candidate
            return _FakeLock(self, key, candidate, acquired=True)

    def get(self, key: str) -> str | None:
        with self.mutex:
            return self.locks.get(key)

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(shared_live_cache, "cache_get_json", self.get_json)
        monkeypatch.setattr(shared_live_cache, "cache_set_json", self.set_json)
        monkeypatch.setattr(shared_live_cache, "acquire_provider_lock", self.acquire)
        monkeypatch.setattr(shared_live_cache, "_redis_client", lambda: self)


@pytest.fixture
def live_backend(monkeypatch: pytest.MonkeyPatch) -> _LiveBackend:
    backend = _LiveBackend()
    backend.install(monkeypatch)
    return backend


def test_shared_live_cache_single_flight_and_original_timestamp(
    live_backend: _LiveBackend,
) -> None:
    calls = 0
    calls_lock = threading.Lock()

    def producer() -> dict[str, Any]:
        nonlocal calls
        with calls_lock:
            calls += 1
        time.sleep(0.05)
        return {"items": [1], "source_quality": "live", "fetched_at": "2026-07-16T10:00:00"}

    def run() -> Any:
        return shared_live_cache.load_live_success(
            cache_key("test_live", "same"),
            producer,
            ttl_seconds=20,
            is_success=lambda value: value.get("source_quality") == "live",
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = [future.result() for future in [pool.submit(run) for _ in range(8)]]

    assert calls == 1
    assert all(result.value["fetched_at"] == "2026-07-16T10:00:00" for result in results)
    assert sum(result.hit for result in results) == 7
    assert live_backend.ttls[cache_key("test_live", "same")] == 20


def test_realtime_quote_canonical_batch_hit_and_failure_not_cached(
    monkeypatch: pytest.MonkeyPatch,
    live_backend: _LiveBackend,
) -> None:
    calls: list[list[str]] = []

    def success(codes: list[str]) -> list[dict[str, Any]]:
        calls.append(codes)
        return [
            {"ts_code": code, "status": "OK", "quote_time": "2026-07-16T10:00:01"}
            for code in codes
        ]

    monkeypatch.setattr(tencent, "_fetch_realtime_quotes_uncached", success)
    first = tencent.fetch_realtime_quotes(["600000.SH", "000001.SZ"])
    second = tencent.fetch_realtime_quotes(["000001.SZ", "600000.SH"])

    assert calls == [["000001.SZ", "600000.SH"]]
    assert [row["ts_code"] for row in first] == ["600000.SH", "000001.SZ"]
    assert [row["ts_code"] for row in second] == ["000001.SZ", "600000.SH"]
    assert all(row["quote_time"] == "2026-07-16T10:00:01" for row in first + second)

    failed_calls = 0

    def failure(codes: list[str]) -> list[dict[str, Any]]:
        nonlocal failed_calls
        failed_calls += 1
        return [{"ts_code": codes[0], "status": "ERROR:down"}]

    monkeypatch.setattr(tencent, "_fetch_realtime_quotes_uncached", failure)
    assert tencent.fetch_realtime_quotes(["300001.SZ"])[0]["status"] == "ERROR:down"
    assert tencent.fetch_realtime_quotes(["300001.SZ"])[0]["status"] == "ERROR:down"
    assert failed_calls == 2
    assert cache_key("tencent_realtime_quotes", "300001.SZ") not in live_backend.values


def test_intraday_cache_skips_entire_three_source_chain_and_keeps_fetched_at(
    monkeypatch: pytest.MonkeyPatch,
    live_backend: _LiveBackend,
) -> None:
    calls = 0
    payload = {
        "ts_code": "600000.SH",
        "today_points": [{"time": "10:00:00", "price": 10.0}],
        "previous_points": [],
        "fetched_at": "2026-07-16T10:00:02",
    }

    def producer(_code: str, _symbol: str) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return payload

    monkeypatch.setattr(intraday, "_fetch_intraday_quote_uncached", producer)
    first = intraday.fetch_intraday_quote("600000.SH")
    second = intraday.fetch_intraday_quote("600000.SH")

    assert calls == 1
    assert first == second == payload
    assert live_backend.ttls[cache_key("intraday_quote", "600000.SH")] == 15


def test_industry_live_cache_does_not_absorb_last_good_or_degraded_paths(
    monkeypatch: pytest.MonkeyPatch,
    live_backend: _LiveBackend,
) -> None:
    primary_calls = 0
    monkeypatch.setattr(fund_flow, "_store_fund_flow_last_good", lambda _result: None)

    def live_primary(_url: str, referer: str | None = None) -> dict[str, Any]:
        del referer
        nonlocal primary_calls
        primary_calls += 1
        return {"data": {"diff": [{"f12": "BK1", "f14": "半导体", "f62": 1.0}]}}

    monkeypatch.setattr(fund_flow, "eastmoney_get_json", live_primary)
    first = fund_flow.fetch_industry_fund_flow(page_size=30)
    second = fund_flow.fetch_industry_fund_flow(page_size=30)
    assert primary_calls == 1
    assert first == second and first["source_quality"] == "live"
    assert first["fetched_at"] == second["fetched_at"]

    def down_primary(_url: str, referer: str | None = None) -> dict[str, Any]:
        del referer
        nonlocal primary_calls
        primary_calls += 1
        raise RuntimeError("eastmoney down")

    monkeypatch.setattr(fund_flow, "eastmoney_get_json", down_primary)
    monkeypatch.setattr(fund_flow, "fetch_ths_industry_fund_flow", lambda **_kwargs: [])
    monkeypatch.setattr(
        fund_flow,
        "_http_get_stockstar_html",
        lambda: (_ for _ in ()).throw(RuntimeError("stockstar down")),
    )
    monkeypatch.setattr(
        fund_flow,
        "_load_fund_flow_last_good",
        lambda: {"items": [{"name": "旧值"}], "fetched_at": "2026-07-15T09:30:00"},
    )
    stale_1 = fund_flow.fetch_industry_fund_flow(page_size=31)
    stale_2 = fund_flow.fetch_industry_fund_flow(page_size=31)

    assert stale_1 == stale_2
    assert stale_1["source_quality"] == "stale_cache"
    assert stale_1["fetched_at"] == "2026-07-15T09:30:00"
    assert primary_calls == 3  # live once + stale path twice: stale/degraded results never enter live cache
    assert cache_key("industry_fund_flow", "live", 31) not in live_backend.values


def test_hot_stocks_and_concepts_share_one_raw_ths_response(
    monkeypatch: pytest.MonkeyPatch,
    live_backend: _LiveBackend,
) -> None:
    http_calls = 0
    persist_calls = 0
    upstream = {
        "status_code": 0,
        "data": {
            "stock_list": [
                {
                    "code": "600584",
                    "market": 17,
                    "name": "长电科技",
                    "order": 1,
                    "rate": "100",
                    "tag": {"concept_tag": ["先进封装"]},
                }
            ]
        },
    }

    def fetch(_url: str, **_kwargs: Any) -> bytes:
        nonlocal http_calls
        http_calls += 1
        return json.dumps(upstream, ensure_ascii=False).encode("utf-8")

    def persist(_rows: list[dict[str, Any]], **_kwargs: Any) -> int:
        nonlocal persist_calls
        persist_calls += 1
        return 1

    monkeypatch.setattr(ths_hot, "_http_get", fetch)
    monkeypatch.setattr(ths_hot, "_persist_hot_stocks", persist)
    monkeypatch.setattr(ths_hot, "cache_get_json", live_backend.get_json)

    stocks = ths_hot.fetch_hot_stocks(hot_type="hour", list_type="normal", limit=50)
    concepts = ths_hot.hot_concepts_summary()
    original_fetched_at = live_backend.values[cache_key("ths_hot_raw", "hour", "normal")]["fetched_at"]

    assert stocks[0]["ts_code"] == "600584.SH"
    assert concepts[0]["concept"] == "先进封装"
    assert http_calls == 1 and persist_calls == 1
    assert ths_hot.fetched_at() == original_fetched_at
    assert live_backend.ttls[cache_key("ths_hot_raw", "hour", "normal")] == 60
