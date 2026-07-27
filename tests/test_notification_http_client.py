from __future__ import annotations

import json

import pytest

import src.services.ops.notification_service as service
from src.infrastructure.http_client import HttpClientError


class _FakeResponse:
    def __init__(self, content: bytes) -> None:
        self.content = content

    def text(self, encoding: str = "utf-8", errors: str = "replace") -> str:
        return self.content.decode(encoding, errors=errors)


def test_notification_http_post_json_uses_http_client(monkeypatch):
    calls = []

    class FakeClient:
        def request(self, method, url, *, data=None, headers=None, timeout=None, **kwargs):
            calls.append({
                "method": method,
                "url": url,
                "data": data,
                "headers": headers,
                "timeout": timeout,
                "kwargs": kwargs,
            })
            return _FakeResponse(json.dumps({"ok": True}).encode("utf-8"))

    monkeypatch.setattr(service, "get_shared_http_client", lambda: FakeClient())

    assert service._http_post_json("https://notify.example.test", {"text": "沪深"}, timeout=7) == {"ok": True}
    assert calls == [
        {
            "method": "POST",
            "url": "https://notify.example.test",
            "data": json.dumps({"text": "沪深"}, ensure_ascii=False).encode("utf-8"),
            "headers": {
                "Content-Type": "application/json; charset=utf-8",
                "User-Agent": "AStockAssistant/0.1",
            },
            "timeout": 7,
            "kwargs": {},
        }
    ]


def test_notification_http_error_keeps_notifier_error(monkeypatch):
    class FailingClient:
        def request(self, *args, **kwargs):
            raise HttpClientError("HTTP 500", status_code=500, body="bad body")

    monkeypatch.setattr(service, "get_shared_http_client", lambda: FailingClient())

    with pytest.raises(service.NotifierError, match="HTTP 500 bad body"):
        service._http_post_json("https://notify.example.test", {"text": "沪深"})


def test_notification_network_error_keeps_notifier_error(monkeypatch):
    class FailingClient:
        def request(self, *args, **kwargs):
            raise HttpClientError("boom")

    monkeypatch.setattr(service, "get_shared_http_client", lambda: FailingClient())

    with pytest.raises(service.NotifierError, match="网络不可达: boom"):
        service._http_post_json("https://notify.example.test", {"text": "沪深"})
