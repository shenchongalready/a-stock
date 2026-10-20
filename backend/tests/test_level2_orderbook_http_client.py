from __future__ import annotations

import src.services.market.level2_orderbook_service as service


def test_level2_qt_line_uses_http_client_with_gbk(monkeypatch):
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
            return 'v_sh600000="1~浦发银行";'

    monkeypatch.setattr(service, "get_shared_http_client", lambda: FakeClient())

    assert service._fetch_qt_line("sh600000") == 'v_sh600000="1~浦发银行";'
    assert calls == [
        {
            "url": "https://qt.gtimg.cn/q=sh600000",
            "headers": {
                "User-Agent": service.UA,
                "Referer": "https://stockapp.finance.qq.com/",
            },
            "timeout": 8,
            "encoding": "gbk",
            "errors": "replace",
            "kwargs": {},
        }
    ]
