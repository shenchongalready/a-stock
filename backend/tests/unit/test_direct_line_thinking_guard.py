"""LLM 直连结构化任务必须显式关闭思考模式，避免 reasoning 吃光小输出预算。"""
from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import pytest

import src.services.news.news_entity_linking_service as entity_linking
import src.services.news.news_theme_service as news_theme
from src.services.ops import config_service

pytestmark = pytest.mark.unit


_THINKING_DISABLED = {"thinking": {"type": "disabled"}}
_RUNTIME_PROFILE = {
    "id": 7,
    "api_key": "test-key",
    "timeout_seconds": 30,
    "max_retries": 1,
    "provider": "DEEPSEEK",
}


def _runtime_profile(model: str) -> dict[str, Any]:
    return {
        **_RUNTIME_PROFILE,
        "base_url": "https://api.deepseek.com/v1" if "deepseek" in model.lower() else "https://relay.example/v1",
        "model": model,
    }


@pytest.mark.parametrize(
    ("model", "expected_extra"),
    [
        ("deepseek-v4-pro", _THINKING_DISABLED),
        ("gpt-5.5", None),
    ],
)
def test_news_theme_direct_calls_use_model_aware_thinking(
    monkeypatch: pytest.MonkeyPatch,
    model: str,
    expected_extra: dict[str, Any] | None,
) -> None:
    calls: list[dict[str, Any]] = []
    runtime_profile = _runtime_profile(model)

    class FakeLLMClient:
        def __init__(self, **kwargs: Any) -> None:
            assert kwargs["model"] == model

        def chat(self, messages: list[dict[str, str]], **kwargs: Any) -> Any:
            calls.append(kwargs)
            is_translation = messages[0]["content"].startswith("Translate")
            content = "中文标题" if is_translation else '{"tags":[{"theme_id":3,"confidence":0.9}]}'
            return SimpleNamespace(
                content=content,
                model=model,
                latency_ms=1,
                usage={},
            )

    monkeypatch.setattr(news_theme, "LLMClient", FakeLLMClient)
    monkeypatch.setattr(config_service, "record_external_call_audit", lambda **_kwargs: {"id": 11})

    tags = news_theme._llm_tags_for_news(
        {"id": 101, "title": "AI chip", "summary": "summary", "source": "test"},
        [{"id": 3, "slug": "ai-chip", "name": "AI 芯片", "category": "算力"}],
        runtime_profile,
        user_id=1,
        profile_id=7,
    )
    title = news_theme._translate_title(
        {"id": 101, "title": "AI chip"},
        runtime_profile,
        user_id=1,
        profile_id=7,
    )

    assert tags and title == "中文标题"
    assert [call["max_tokens"] for call in calls] == [500, 120]
    assert all(call["extra"] == expected_extra for call in calls)


@pytest.mark.parametrize(
    ("model", "expected_extra"),
    [
        ("deepseek-v4-flash", _THINKING_DISABLED),
        ("gpt-5.5", None),
    ],
)
def test_entity_disambiguation_direct_call_uses_model_aware_thinking(
    monkeypatch: pytest.MonkeyPatch,
    model: str,
    expected_extra: dict[str, Any] | None,
) -> None:
    calls: list[dict[str, Any]] = []
    runtime_profile = _runtime_profile(model)

    class FakeLLMClient:
        def __init__(self, **kwargs: Any) -> None:
            assert kwargs["model"] == model

        def chat(self, _messages: list[dict[str, str]], **kwargs: Any) -> Any:
            calls.append(kwargs)
            return SimpleNamespace(content='{"ts_code":"000591.SZ"}')

    @contextmanager
    def fake_session_scope():
        yield object()

    def fake_run_entity_disambiguation(*, llm_call: Any, **_kwargs: Any) -> dict[str, Any]:
        return {"content": llm_call("prompt")}

    monkeypatch.setattr("src.infrastructure.llm_client.LLMClient", FakeLLMClient)
    monkeypatch.setattr("src.infrastructure.postgres.session_scope", fake_session_scope)
    monkeypatch.setattr(config_service, "get_llm_runtime_profile", lambda *_args: runtime_profile)
    monkeypatch.setattr(entity_linking, "run_entity_disambiguation", fake_run_entity_disambiguation)

    result = entity_linking.run_entity_disambiguation_db()

    assert result == {"content": '{"ts_code":"000591.SZ"}'}
    assert len(calls) == 1
    assert calls[0]["max_tokens"] == 100
    assert calls[0]["extra"] == expected_extra
