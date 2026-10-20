from __future__ import annotations

import src.services.market.dragon_tiger_market_service as service


def test_stockstar_fallback_uses_http_client_with_gb2312(monkeypatch):
    calls = []

    class FakeClient:
        def get_text(self, url, *, headers=None, timeout=None, encoding="utf-8", errors="replace", **kwargs):
            calls.append({
                "url": url,
                "headers": headers,
                "timeout": timeout,
                "encoding": encoding,
                "errors": errors,
                "kwargs": kwargs,
            })
            return "行业资金"

    monkeypatch.setattr(service, "get_shared_http_client", lambda: FakeClient())

    assert service._http_get_stockstar_html() == "行业资金"
    assert calls == [
        {
            "url": service.STOCKSTAR_INDUSTRY_URL,
            "headers": {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Referer": "https://quote.stockstar.com/",
            },
            "timeout": 12,
            "encoding": "gb2312",
            "errors": "replace",
            "kwargs": {},
        }
    ]
