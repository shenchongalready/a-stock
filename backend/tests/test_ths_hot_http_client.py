from __future__ import annotations

import json

import pytest

import src.services.providers.ths_hot_service as service
from src.infrastructure.http_client import HttpClientError


def test_ths_hot_http_get_uses_http_client(monkeypatch):
    calls = []
    payload = {"status_code": 0, "data": {"stock_list": []}}

    class FakeResponse:
        headers = {}
        content = json.dumps(payload).encode("utf-8")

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

    assert json.loads(service._http_get("https://dq.10jqka.com.cn/test", timeout=5).decode("utf-8")) == payload
    assert calls == [
        {
            "method": "GET",
            "url": "https://dq.10jqka.com.cn/test",
            "headers": {
                "User-Agent": service.UA,
                "Accept": "application/json,text/plain,*/*",
                "Accept-Encoding": "gzip",
                "Referer": "https://q.10jqka.com.cn/",
            },
            "timeout": 5,
            "kwargs": {},
        }
    ]


def test_ths_hot_http_client_error_keeps_runtime_error_when_no_cache(monkeypatch):
    class FailingClient:
        def request(self, *args, **kwargs):
            raise HttpClientError("boom")

    monkeypatch.setattr(service, "get_shared_http_client", lambda: FailingClient())
    monkeypatch.setattr(service, "_cached_hot_stocks", lambda **kwargs: [])

    with pytest.raises(RuntimeError, match="ths_hot http fail: boom"):
        service.fetch_hot_stocks(limit=1)
