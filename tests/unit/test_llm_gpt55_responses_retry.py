"""回炉(2026-07-14):Responses API 空输出有限重试 + usage 先提后判。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import src.infrastructure.llm_client as lc

pytestmark = pytest.mark.unit

_USAGE = {"input_tokens": 6600, "output_tokens": 0, "total_tokens": 6600}
_EMPTY = {"model": "gpt-5.5", "output": [], "usage": _USAGE}
_GOOD = {
    "model": "gpt-5.5",
    "output": [{"type": "message", "content": [{"type": "output_text", "text": "正文"}]}],
    "usage": {"input_tokens": 6600, "output_tokens": 300, "total_tokens": 6900},
}


def _wire(monkeypatch: pytest.MonkeyPatch, bodies: list[dict], meter: list) -> dict:
    state = {"calls": 0}

    def fake_request(method, url, headers=None, data=None, timeout=None, retries=0):
        body = bodies[min(state["calls"], len(bodies) - 1)]
        state["calls"] += 1
        return SimpleNamespace(text=lambda *a, **k: json.dumps(body, ensure_ascii=False))

    monkeypatch.setattr(lc, "get_shared_http_client", lambda: SimpleNamespace(request=fake_request))
    monkeypatch.setattr(lc, "check_llm_budget", lambda **kw: {"allowed": True})
    monkeypatch.setattr(lc, "record_llm_usage", lambda **kw: meter.append({"status": kw.get("status"), "usage": kw.get("usage")}))
    monkeypatch.setattr(lc.time, "sleep", lambda seconds: None)
    return state


def _client(max_retries: int = 2) -> lc.LLMClient:
    return lc.LLMClient(base_url="https://relay.example/v1", api_key="sk", model="gpt-5.5", timeout=5, max_retries=max_retries)


def test_empty_output_retries_then_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    meter: list = []
    state = _wire(monkeypatch, [_EMPTY, _GOOD], meter)
    out = _client().chat([{"role": "user", "content": "x"}])
    assert out.content == "正文" and state["calls"] == 2  # 空输出重试一次后成功
    assert [m["status"] for m in meter] == ["FAILED", "OK"]
    assert meter[0]["usage"]["total_tokens"] == 6600  # 中间空输出尝试计量照记(费用真实发生)


def test_empty_output_exhausts_and_raises_with_usage(monkeypatch: pytest.MonkeyPatch) -> None:
    meter: list = []
    state = _wire(monkeypatch, [_EMPTY], meter)
    with pytest.raises(lc.LLMClientError) as exc_info:
        _client(max_retries=2).chat([{"role": "user", "content": "x"}])
    assert state["calls"] == 3  # budget 2 → 3 次尝试
    assert getattr(exc_info.value, "usage", {}).get("total_tokens") == 6600  # 终失败异常携 usage(llm_calls 失败行用)
    assert [m["status"] for m in meter] == ["FAILED", "FAILED", "FAILED"]
    assert all(m["usage"] and m["usage"]["prompt_tokens"] == 6600 for m in meter)  # 失败行 usage 全非空·尾部无双记


def test_responses_retry_budget_capped_at_two(monkeypatch: pytest.MonkeyPatch) -> None:
    meter: list = []
    state = _wire(monkeypatch, [_EMPTY], meter)
    with pytest.raises(lc.LLMClientError):
        _client(max_retries=5).chat([{"role": "user", "content": "x"}])
    assert state["calls"] == 3  # ★cap 2(单次 ~52s·重试放大延迟不能高)·非 env 的 5


def test_chat_protocol_parse_failure_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    meter: list = []
    state = _wire(monkeypatch, [{"model": "deepseek-v4-flash", "no_choices": True}], meter)
    client = lc.LLMClient(base_url="https://relay.example/v1", api_key="sk", model="deepseek-v4-flash", timeout=5, max_retries=2)
    with pytest.raises(lc.LLMClientError):
        client.chat([{"role": "user", "content": "x"}])
    assert state["calls"] == 1  # chat 路解析失败仍硬失败·不入重试(不回归)
