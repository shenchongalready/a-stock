"""LLM-GPT55-PROTOCOL(2026-07-14):Responses API 支持——协议 by-model 显式选/请求映射/
响应解析/usage 归一化/chat 路不回归。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import src.infrastructure.llm_client as lc
from src.config.llm_protocol_config import resolve_llm_protocol

pytestmark = pytest.mark.unit


# ---- 协议选择 ---------------------------------------------------------------

def test_protocol_by_model_prefix_and_explicit() -> None:
    assert resolve_llm_protocol("gpt-5.5") == "responses"  # 默认 gpt-5 前缀命中全族
    assert resolve_llm_protocol("gpt-5.4-mini") == "responses"
    assert resolve_llm_protocol("deepseek-v4-flash") == "chat"
    assert resolve_llm_protocol(None) == "chat"


def test_protocol_env_override_only_for_env_model(monkeypatch: pytest.MonkeyPatch) -> None:
    import src.config.llm_protocol_config as pc

    monkeypatch.setattr(pc, "LLM_API_PROTOCOL", "chat")
    assert pc.resolve_llm_protocol("gpt-5.5", env_model="gpt-5.5") == "chat"  # .env 模型被覆盖
    assert pc.resolve_llm_protocol("gpt-5.5", env_model="other") == "responses"  # 非 .env 模型不受影响


# ---- 请求/响应(经 chat() 全链·mock HTTP) -----------------------------------

_RESPONSES_BODY = {
    "id": "resp_1",
    "model": "gpt-5.5",
    "output": [
        {"type": "message", "content": [{"type": "output_text", "text": "简报正文"}]}
    ],
    "usage": {
        "input_tokens": 6600,
        "output_tokens": 400,
        "total_tokens": 7000,
        "input_tokens_details": {"cached_tokens": 6000},
    },
}


def _wire_http(monkeypatch: pytest.MonkeyPatch, response_body: dict, captured: dict) -> None:
    def fake_request(method, url, headers=None, data=None, timeout=None, retries=0):
        captured["url"] = url
        captured["body"] = json.loads(data.decode("utf-8"))
        return SimpleNamespace(text=lambda *a, **k: json.dumps(response_body, ensure_ascii=False))

    monkeypatch.setattr(lc, "get_shared_http_client", lambda: SimpleNamespace(request=fake_request))
    monkeypatch.setattr(lc, "check_llm_budget", lambda **kw: {"allowed": True})
    monkeypatch.setattr(lc, "record_llm_usage", lambda **kw: None)


def _client() -> lc.LLMClient:
    return lc.LLMClient(base_url="https://relay.example/v1", api_key="sk", model="gpt-5.5", timeout=5, max_retries=0)


def test_responses_request_shape_and_parse(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}
    _wire_http(monkeypatch, _RESPONSES_BODY, captured)
    out = _client().chat([{"role": "user", "content": "盘前"}], max_tokens=800, temperature=0.3)

    assert captured["url"].endswith("/responses")  # 协议命中走 /v1/responses
    body = captured["body"]
    assert body["input"] == [{"role": "user", "content": "盘前"}]  # messages→input
    assert body["max_output_tokens"] == 800 and "max_tokens" not in body  # max_tokens→max_output_tokens
    assert "messages" not in body
    # 增补 O:gpt-5 omit temperature 是模型族级规则——responses 路同 chat 路不传(传了同样被拒 400)
    assert "temperature" not in body
    assert out.content == "简报正文"
    assert out.raw == _RESPONSES_BODY  # ★raw 存整包(O-C RAWCAP 复用)


def test_responses_usage_normalized(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}
    _wire_http(monkeypatch, _RESPONSES_BODY, captured)
    out = _client().chat([{"role": "user", "content": "x"}])
    assert out.usage["prompt_tokens"] == 6600  # input_tokens → prompt_tokens(metering 下游无感)
    assert out.usage["completion_tokens"] == 400
    assert out.usage["total_tokens"] == 7000
    assert out.usage["cached_tokens"] == 6000  # 可选随附


def test_responses_convenience_output_text_field(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}
    _wire_http(monkeypatch, {"model": "gpt-5.5", "output_text": "便捷字段", "usage": {}}, captured)
    out = _client().chat([{"role": "user", "content": "x"}])
    assert out.content == "便捷字段"


def test_chat_protocol_path_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}
    chat_body = {
        "model": "deepseek-v4-flash",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }
    _wire_http(monkeypatch, chat_body, captured)
    client = lc.LLMClient(base_url="https://relay.example/v1", api_key="sk", model="deepseek-v4-flash", timeout=5, max_retries=0)
    out = client.chat([{"role": "user", "content": "x"}], max_tokens=100, temperature=0.2)

    assert captured["url"].endswith("/chat/completions")  # 非命中模型走现路
    body = captured["body"]
    assert body["messages"] and body["max_tokens"] == 100 and body["temperature"] == 0.2
    assert "input" not in body and "max_output_tokens" not in body
    assert out.content == "ok" and out.usage["total_tokens"] == 15