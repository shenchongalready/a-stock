from __future__ import annotations

import httpx
import pytest

from src.infrastructure.http_client import HttpClient, HttpClientError


def test_http_client_retries_transient_status(monkeypatch) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503, text="busy")
        return httpx.Response(200, content=b"ok")

    monkeypatch.setattr("src.infrastructure.http_client.time.sleep", lambda seconds: None)
    client = HttpClient(transport=httpx.MockTransport(handler), max_retries=1)
    try:
        assert client.get_bytes("https://example.test/data") == b"ok"
        assert calls == 2
    finally:
        client.close()


def test_http_client_raises_non_retryable_status() -> None:
    client = HttpClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(404, text="missing")),
        max_retries=2,
    )
    try:
        with pytest.raises(HttpClientError) as exc_info:
            client.get_text("https://example.test/missing")
        assert exc_info.value.status_code == 404
        assert exc_info.value.body == "missing"
    finally:
        client.close()


def test_http_client_retries_transport_error(monkeypatch) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectTimeout("slow")
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr("src.infrastructure.http_client.time.sleep", lambda seconds: None)
    client = HttpClient(transport=httpx.MockTransport(handler), max_retries=1)
    try:
        assert client.get_json("https://example.test/json") == {"ok": True}
        assert calls == 2
    finally:
        client.close()
