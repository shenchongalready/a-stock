from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pandas as pd
import pytest

from src.repositories.mootdx_provider import MootdxProvider, MootdxProviderError
from src.services.market import market_data_service
from src.services.providers import mootdx_quote_service


class _FakeMootdxClient:
    def __init__(self) -> None:
        self.closed = False
        self.calls: list[dict[str, object]] = []

    def bars(self, *, symbol: str, frequency: str, offset: int):
        self.calls.append({"symbol": symbol, "frequency": frequency, "offset": offset})
        return pd.DataFrame(
            [
                {"datetime": "2026-06-15 09:31", "open": "10.00", "high": "10.20", "low": "9.90", "close": "10.10", "vol": "1000", "amount": "10100"},
                {"datetime": "2026-06-15 09:32", "open": "10.10", "high": "10.40", "low": "10.00", "close": "10.35", "vol": "1200", "amount": "12420"},
            ]
        )

    def close(self) -> None:
        self.closed = True


def test_mootdx_provider_normalizes_minute_bars_and_uses_socket_timeout(monkeypatch) -> None:
    fake_client = _FakeMootdxClient()
    timeouts: list[float | None] = []

    monkeypatch.setattr("src.repositories.mootdx_provider.socket.getdefaulttimeout", lambda: None)
    monkeypatch.setattr("src.repositories.mootdx_provider.socket.setdefaulttimeout", lambda value: timeouts.append(value))

    provider = MootdxProvider(timeout_seconds=3, quotes_factory=lambda **_kwargs: fake_client)
    bars = provider.fetch_bars("000001.SZ", frequency="1m", limit=20)

    assert timeouts == [3.0, None]
    assert fake_client.closed is True
    assert fake_client.calls == [{"symbol": "000001", "frequency": "1m", "offset": 20}]
    assert bars[-1]["ts_code"] == "000001.SZ"
    assert bars[-1]["price"] == Decimal("10.35")
    assert bars[-1]["price_time"] == datetime(2026, 6, 15, 9, 32)
    assert bars[-1]["source"] == "mootdx.tdx_tcp"


def test_mootdx_quote_service_records_health_and_intraday_basis(monkeypatch) -> None:
    records: list[dict[str, object]] = []

    class FakeProvider:
        def __init__(self, *, timeout_seconds: int | float):
            self.timeout_seconds = timeout_seconds

        def fetch_latest_minute_price(self, ts_code: str):
            return {
                "ts_code": ts_code,
                "price": Decimal("10.35"),
                "price_time": datetime(2026, 6, 15, 9, 32),
                "source": "mootdx.tdx_tcp.1m",
            }

    monkeypatch.setattr(mootdx_quote_service, "MootdxProvider", FakeProvider)
    monkeypatch.setattr(mootdx_quote_service, "record_source_health", lambda **kwargs: records.append(kwargs))

    quote = mootdx_quote_service.fetch_latest_intraday_price("000001.SZ", timeout_seconds=3)

    assert quote["price"] == Decimal("10.35")
    assert quote["price_basis"] == "INTRADAY_1M"
    assert quote["source"] == "mootdx.tdx_tcp.1m"
    assert records[-1]["source_key"] == "mootdx"
    assert records[-1]["status"] in {"OK", "SLOW"}
    assert records[-1]["sample_size"] == 1


def test_sync_daily_quotes_falls_back_to_mootdx_and_labels_source(monkeypatch) -> None:
    class ExplodingTushareClient:
        def get_daily_quotes(self, *, ts_code: str, start_date: date | None = None, end_date: date | None = None):
            raise RuntimeError("tushare unavailable")

    class FakeTimescaleStore:
        def __init__(self) -> None:
            self.rows = []

        def upsert_daily_quotes(self, rows, *, ingest_batch_id: str) -> int:
            self.rows = rows
            return len(rows)

    fake_store = FakeTimescaleStore()
    monkeypatch.setattr(market_data_service.config_service, "make_system_tushare_client", lambda *a, **k: ExplodingTushareClient())
    monkeypatch.setattr(market_data_service, "_TIMESCALE_STORE", fake_store)
    monkeypatch.setattr(
        market_data_service,
        "fetch_mootdx_daily_quotes",
        lambda **_kwargs: [
            {
                "ts_code": "000001.SZ",
                "trade_date": date(2026, 6, 15),
                "open": Decimal("10.00"),
                "high": Decimal("10.50"),
                "low": Decimal("9.90"),
                "close": Decimal("10.30"),
                "vol": Decimal("1000"),
                "amount": Decimal("10300"),
                "source": "mootdx.tdx_tcp.daily",
            }
        ],
    )

    result = market_data_service.sync_daily_quotes(
        ts_code="000001.SZ",
        start_date=date(2026, 6, 15),
        end_date=date(2026, 6, 15),
    )

    assert result["synced"] == 1
    assert result["timescale_synced"] == 1
    assert result["source"] == "mootdx.tdx_tcp.daily"
    assert result["fallback_used"] is True
    assert fake_store.rows[0]["close"] == Decimal("10.30")


@pytest.mark.integration
def test_mootdx_provider_fetches_minute_bars_over_tcp() -> None:
    pytest.importorskip("mootdx")
    provider = MootdxProvider(timeout_seconds=5)
    try:
        bars = provider.fetch_bars("000001.SZ", frequency="1m", limit=2)
    except MootdxProviderError as exc:
        pytest.skip(f"mootdx TCP unavailable: {exc}")

    assert bars
    assert bars[-1]["ts_code"] == "000001.SZ"
    assert bars[-1]["price"] is not None
