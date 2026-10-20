from datetime import date

import src.services.market.intraday_quote_service as service
from src.services.market.intraday_quote_service import fetch_intraday_quote


def test_intraday_http_get_text_uses_http_client_and_preserves_gbk(monkeypatch):
    calls = []

    class FakeResponse:
        headers = {}
        content = "涨停".encode("gbk")

    class FakeClient:
        def request(self, method, url, *, headers=None, timeout=None, **kwargs):
            calls.append({
                "method": method,
                "url": url,
                "headers": headers,
                "timeout": timeout,
                "kwargs": kwargs,
            })
            return FakeResponse()

    monkeypatch.setattr(service, "get_shared_http_client", lambda: FakeClient())

    assert service._http_get_text("https://quotes.sina.cn/test", timeout=7) == "涨停"
    assert calls == [
        {
            "method": "GET",
            "url": "https://quotes.sina.cn/test",
            "headers": {
                "User-Agent": service.UA,
                "Accept": "*/*",
                "Accept-Encoding": "gzip",
                "Referer": "https://finance.sina.com.cn/",
            },
            "timeout": 7,
            "kwargs": {},
        }
    ]


def test_intraday_quote_returns_today_previous_and_prev_close(monkeypatch):
    monkeypatch.setattr(
        service,
        "_fetch_sina_kline",
        lambda symbol: [
            {
                "day": "2026-06-11 14:59:00",
                "close": "10.80",
                "volume": "1000",
                "amount": "1080000",
            },
            {
                "day": "2026-06-11 15:00:00",
                "close": "10.90",
                "volume": "2000",
                "amount": "2180000",
            },
            {
                "day": "2026-06-12 09:30:00",
                "close": "11.00",
                "volume": "1000",
                "amount": "1100000",
            },
        ],
    )
    monkeypatch.setattr(
        service,
        "_fetch_sina_minline",
        lambda symbol: (
            [
                {"time": "09:30:00", "price": 11.0, "avg_price": 11.0, "volume": 100000, "amount": None},
                {"time": "09:31:00", "price": 11.1, "avg_price": 11.05, "volume": 120000, "amount": None},
            ],
            date(2026, 6, 12),
        ),
    )
    monkeypatch.setattr(service, "_fetch_tencent_minute", lambda symbol: ([], None))
    monkeypatch.setattr(
        service,
        "list_daily_quotes",
        lambda ts_code, limit=5: [{"trade_date": date(2026, 6, 12), "pre_close": 10.9}],
    )
    monkeypatch.setattr(service, "fetch_realtime_quote", lambda ts_code: {"pre_close": 10.88})

    result = fetch_intraday_quote("000001.SZ")

    assert result["ts_code"] == "000001.SZ"
    assert result["trade_date"] == "2026-06-12"
    assert result["prev_trade_date"] == "2026-06-11"
    assert result["prev_close"] == 10.9
    assert result["today_points"][1] == {
        "time": "09:31:00",
        "price": 11.1,
        "avg_price": 11.05,
        "volume": 120000,
        "amount": None,
    }
    assert "amount" in result["today_points"][1]
    assert result["previous_points"][-1]["time"] == "15:00:00"
    assert result["previous_points"][-1]["price"] == 10.9
    assert result["previous_points"][-1]["amount"] == 2180000.0
    assert "sina_minline" in result["source"]["primary"]


def test_intraday_quote_supports_major_indices_and_uses_price_as_avg_for_previous_index(monkeypatch):
    monkeypatch.setattr(
        service,
        "_fetch_sina_kline",
        lambda symbol: [
            {
                "day": "2026-06-11 15:00:00",
                "close": "3980.000",
                "volume": "100000000",
                "amount": "2000000000",
            },
            {
                "day": "2026-06-12 09:30:00",
                "close": "4017.865",
                "volume": "748744200",
                "amount": "16399393182.90",
            },
        ],
    )
    monkeypatch.setattr(service, "_fetch_sina_minline", lambda symbol: ([], None))
    monkeypatch.setattr(service, "_fetch_tencent_minute", lambda symbol: ([], None))
    monkeypatch.setattr(service, "list_daily_quotes", lambda ts_code, limit=5: [])
    monkeypatch.setattr(service, "fetch_realtime_quote", lambda ts_code: {"pre_close": 4022.686})

    result = fetch_intraday_quote("000001.SH")

    assert result["ts_code"] == "000001.SH"
    assert result["trade_date"] == "2026-06-12"
    assert result["prev_close"] == 4022.686
    assert result["previous_points"][0]["avg_price"] == 3980.0
    assert result["previous_points"][0]["amount"] == 2000000000.0
    assert result["today_points"][0]["time"] == "09:30:00"
    assert result["today_points"][0]["amount"] == 16399393182.9


def test_quote_intraday_route_contract_is_registered():
    source = open("src/api/quote_routes.py", encoding="utf-8").read()

    assert '"/quote/intraday/{ts_code}"' in source
    assert "fetch_intraday_quote(ts_code.upper())" in source
