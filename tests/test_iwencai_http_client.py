"""问财 provider 走 http_client 基座 + 错误降级(QuantAPI 版·随 provider 换官方端点重写)。"""
from __future__ import annotations

import json

import src.services.providers.iwencai_nl_service as service
from src.infrastructure.http_client import HttpClientError


class _FakeResponse:
    headers = {}

    def __init__(self, payload: dict) -> None:
        self.content = json.dumps(payload, ensure_ascii=False).encode("utf-8")


def test_iwencai_post_uses_http_client_json_and_token(monkeypatch):
    calls = []
    monkeypatch.setenv(service.TOKEN_ENV, "tok-123")

    class FakeClient:
        def request(self, method, url, *, data=None, headers=None, timeout=None, **kwargs):
            calls.append({"method": method, "url": url, "data": data, "headers": headers, "timeout": timeout})
            return _FakeResponse({"errorcode": 0, "tables": []})

    monkeypatch.setattr(service, "get_shared_http_client", lambda: FakeClient())

    assert service._http_post("今日涨停股") == {"errorcode": 0, "tables": []}
    call = calls[0]
    assert call["method"] == "POST" and call["url"] == service.QUANTAPI_URL
    assert json.loads(call["data"].decode("utf-8")) == {"searchstring": "今日涨停股", "searchtype": "stock"}
    assert call["headers"]["access_token"] == "tok-123"  # 头名即 access_token·非 Bearer
    assert call["headers"]["ifindlang"] == "cn" and call["headers"]["Content-Type"] == "application/json"


def test_iwencai_http_client_error_keeps_fail_downgrade(monkeypatch):
    class FailingClient:
        def request(self, *args, **kwargs):
            raise HttpClientError("blocked")

    monkeypatch.setenv(service.TOKEN_ENV, "tok-123")  # token 已配·网络挂 → FAIL(非 NEED_CONFIG)
    monkeypatch.setattr(service, "get_shared_http_client", lambda: FailingClient())

    result = service.query_iwencai("今日涨停股")

    assert result["status"] == "FAIL"
    assert result["error"] == "blocked"
    assert result["items"] == []
    assert result["x_claw_configured"] is True
