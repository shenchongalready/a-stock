from __future__ import annotations

import gzip

import pytest

import src.services.news.models as news_models
import src.services.news_service as service
from src.infrastructure.http_client import HttpClientError


def test_news_http_get_uses_http_client_and_preserves_gzip(monkeypatch):
    calls = []

    class FakeResponse:
        headers = {"Content-Encoding": "gzip"}
        content = gzip.compress("新闻".encode("utf-8"))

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

    monkeypatch.setattr(news_models, "get_shared_http_client", lambda: FakeClient())

    assert service._http_get("https://news.example.test", headers={"Referer": "https://ref/"}, timeout=9) == "新闻".encode()
    assert calls == [
        {
            "method": "GET",
            "url": "https://news.example.test",
            "headers": {
                "User-Agent": service.UA,
                "Accept-Encoding": "gzip",
                "Referer": "https://ref/",
            },
            "timeout": 9,
            "kwargs": {},
        }
    ]


def test_news_http_client_error_keeps_runtime_error(monkeypatch):
    class FailingClient:
        def request(self, *args, **kwargs):
            raise HttpClientError("boom")

    monkeypatch.setattr(news_models, "get_shared_http_client", lambda: FailingClient())

    with pytest.raises(RuntimeError, match="HTTP 请求失败: boom"):
        service._http_get("https://news.example.test")


def test_data_source_health_keeps_naked_probe_comment() -> None:
    source = open("src/services/data_sync/data_source_health_service.py", encoding="utf-8").read()

    assert "刻意不走 http_client 基座的重试/退避" in source
