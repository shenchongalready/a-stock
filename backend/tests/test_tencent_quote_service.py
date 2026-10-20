from __future__ import annotations

from types import SimpleNamespace

import pytest

import src.services.providers.tencent_quote_service as service
from src.infrastructure.http_client import HttpClientError


@pytest.fixture(autouse=True)
def _bypass_shared_live_cache(monkeypatch):
    monkeypatch.setattr(
        service,
        "load_live_success",
        lambda _key, producer, **_kwargs: SimpleNamespace(value=producer(), hit=False),
    )


def test_tencent_http_get_uses_http_client_and_preserves_gbk(monkeypatch):
    calls = []

    class FakeResponse:
        headers = {}
        content = 'v_sh600000="1~浦发银行~600000~9.32";'.encode("gbk")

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

    raw = service._http_get("https://qt.gtimg.cn/q=sh600000", timeout=6)

    assert service._decode(raw).startswith('v_sh600000="1~浦发银行')
    assert calls == [
        {
            "method": "GET",
            "url": "https://qt.gtimg.cn/q=sh600000",
            "headers": {
                "User-Agent": service.UA,
                "Accept": "*/*",
                "Accept-Encoding": "gzip",
                "Referer": "https://gu.qq.com/",
            },
            "timeout": 6,
            "kwargs": {},
        }
    ]


def test_tencent_http_client_error_keeps_error_quote_downgrade(monkeypatch):
    class FailingClient:
        def request(self, *args, **kwargs):
            raise HttpClientError("boom")

    monkeypatch.setattr(service, "get_shared_http_client", lambda: FailingClient())
    monkeypatch.setattr(service.time, "sleep", lambda _seconds: None)

    rows = service.fetch_realtime_quotes(["600000.SH"])

    assert rows[0]["ts_code"] == "600000.SH"
    assert rows[0]["status"] == "ERROR:boom"
