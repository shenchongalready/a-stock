from __future__ import annotations

import json

import pytest

from src.infrastructure.http_client import HttpClientError, HttpResponse
from src.infrastructure.llm_client import LLMClient, LLMClientBudgetExceeded, LLMClientError


class _FakeHttpClient:
    def __init__(self, outcomes: list[HttpResponse | Exception]) -> None:
        self.outcomes = outcomes
        self.calls: list[dict[str, object]] = []

    def request(self, method: str, url: str, **kwargs):
        self.calls.append({"method": method, "url": url, **kwargs})
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _json_response(body: dict[str, object]) -> HttpResponse:
    return HttpResponse(status_code=200, headers={}, content=json.dumps(body, ensure_ascii=False).encode("utf-8"))


def test_llm_client_uses_shared_http_client_for_non_stream_response(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeHttpClient(
        [
            _json_response(
                {
                    "model": "gpt-test",
                    "choices": [{"message": {"content": "hello"}}],
                    "usage": {"total_tokens": 3},
                }
            )
        ]
    )
    monkeypatch.setattr("src.infrastructure.llm_client.get_shared_http_client", lambda: fake)
    metered: list[dict[str, object]] = []
    monkeypatch.setattr("src.infrastructure.llm_client.record_llm_usage", lambda **kwargs: metered.append(kwargs))

    client = LLMClient(base_url="https://llm.example/v1", api_key="secret", model="gpt-test", timeout=7, max_retries=0)
    response = client.chat(
        [{"role": "user", "content": "hi"}],
        metering_context={"feature": "unit_chat", "task_type": "unit", "user_id": 123},
    )

    assert response.content == "hello"
    assert response.model == "gpt-test"
    assert response.usage == {"total_tokens": 3}
    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "https://llm.example/v1/chat/completions"
    assert call["timeout"] == 7.0
    assert call["retries"] == 0
    assert (call["headers"] or {})["Authorization"] == "Bearer secret"
    assert json.loads(call["data"].decode("utf-8"))["messages"] == [{"role": "user", "content": "hi"}]
    assert metered[0]["feature"] == "unit_chat"
    assert metered[0]["model"] == "gpt-test"
    assert metered[0]["usage"] == {"total_tokens": 3}
    assert metered[0]["status"] == "OK"
    assert metered[0]["context"]["user_id"] == 123


def test_llm_client_preserves_sse_response_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    raw_sse = "\n".join(
        [
            'data: {"id":"1","model":"gpt-test","choices":[{"delta":{"content":"你"}}]}',
            "",
            'data: {"id":"1","model":"gpt-test","choices":[{"delta":{"content":"好"}}],"usage":{"total_tokens":2}}',
            "",
            "data: [DONE]",
            "",
        ]
    )
    fake = _FakeHttpClient([HttpResponse(status_code=200, headers={}, content=raw_sse.encode("utf-8"))])
    monkeypatch.setattr("src.infrastructure.llm_client.get_shared_http_client", lambda: fake)
    monkeypatch.setattr("src.infrastructure.llm_client.record_llm_usage", lambda **kwargs: None)

    client = LLMClient(base_url="https://llm.example/v1", api_key="secret", model="gpt-test", max_retries=0)
    response = client.chat([{"role": "user", "content": "hi"}])

    assert response.content == "你好"
    assert response.model == "gpt-test"
    assert response.usage == {"total_tokens": 2}
    assert response.raw["stream_chunks"] == 2


def test_llm_client_retries_http_client_errors_without_nested_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeHttpClient(
        [
            HttpClientError("slow"),
            _json_response({"model": "gpt-test", "choices": [{"message": {"content": "ok"}}]}),
        ]
    )
    monkeypatch.setattr("src.infrastructure.llm_client.get_shared_http_client", lambda: fake)
    monkeypatch.setattr("src.infrastructure.llm_client.time.sleep", lambda seconds: None)
    monkeypatch.setattr("src.infrastructure.llm_client.record_llm_usage", lambda **kwargs: None)

    client = LLMClient(base_url="https://llm.example/v1", api_key="secret", model="gpt-test", max_retries=1)
    response = client.chat([{"role": "user", "content": "hi"}])

    assert response.content == "ok"
    assert len(fake.calls) == 2
    assert all(call["retries"] == 0 for call in fake.calls)


def test_llm_client_maps_http_status_errors_to_existing_message(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeHttpClient([HttpClientError("HTTP 429", status_code=429, body="too many requests")])
    monkeypatch.setattr("src.infrastructure.llm_client.get_shared_http_client", lambda: fake)
    metered: list[dict[str, object]] = []
    monkeypatch.setattr("src.infrastructure.llm_client.record_llm_usage", lambda **kwargs: metered.append(kwargs))

    client = LLMClient(base_url="https://llm.example/v1", api_key="secret", model="gpt-test", max_retries=0)
    with pytest.raises(LLMClientError, match="LLM HTTP 429: too many requests"):
        client.chat([{"role": "user", "content": "hi"}], metering_context={"feature": "unit_error"})

    assert metered[0]["feature"] == "unit_error"
    assert metered[0]["model"] == "gpt-test"
    assert metered[0]["usage"] is None
    assert metered[0]["status"] == "FAILED"
    assert isinstance(metered[0]["error"], LLMClientError)


def test_llm_client_short_circuits_when_budget_exceeded(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeHttpClient([_json_response({"model": "gpt-test", "choices": [{"message": {"content": "unused"}}]})])
    monkeypatch.setattr("src.infrastructure.llm_client.get_shared_http_client", lambda: fake)
    monkeypatch.setattr(
        "src.infrastructure.llm_client.check_llm_budget",
        lambda **kwargs: {
            "allowed": False,
            "reason": "LLM budget exceeded: per_user_day used=1.5 limit=1.5",
            "scope": "per_user_day",
            "limits": {"per_user_day": "1.5"},
            "usage": {"user_cost": "1.5"},
        },
    )
    metered: list[dict[str, object]] = []
    monkeypatch.setattr("src.infrastructure.llm_client.record_llm_usage", lambda **kwargs: metered.append(kwargs))

    client = LLMClient(base_url="https://llm.example/v1", api_key="secret", model="gpt-test", max_retries=0)
    with pytest.raises(LLMClientBudgetExceeded, match="per_user_day"):
        client.chat([{"role": "user", "content": "hi"}], metering_context={"feature": "unit_budget", "user_id": 7})

    assert fake.calls == []
    assert metered[0]["feature"] == "unit_budget"
    assert metered[0]["status"] == "BUDGET_EXCEEDED"
    assert metered[0]["usage"] is None
    assert isinstance(metered[0]["error"], LLMClientBudgetExceeded)
    assert metered[0]["context"]["metadata"]["budget"]["scope"] == "per_user_day"
