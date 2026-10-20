from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

import src.infrastructure.llm_client as lc
import src.services.llm.llm_service as ls
from src.domain.schemas import LLMChatRequest


pytestmark = pytest.mark.unit


def test_raw_capture_uses_wire_body_after_extra_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek")
    monkeypatch.delenv("DEEPSEEK_REPORT_MODEL", raising=False)
    captured: dict[str, Any] = {}

    class FakeHttp:
        def request(self, method, url, *, headers=None, data=None, timeout=None, retries=0):
            captured["wire_body"] = json.loads(data)
            response = {
                "model": "deepseek-v4-pro",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "完整研报"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
            }
            return SimpleNamespace(text=lambda *args, **kwargs: json.dumps(response, ensure_ascii=False))

    monkeypatch.setattr(lc, "get_shared_http_client", lambda: FakeHttp())
    monkeypatch.setattr(lc, "check_llm_budget", lambda **kwargs: {"allowed": True})
    monkeypatch.setattr(lc, "record_llm_usage", lambda **kwargs: None)
    monkeypatch.setattr(
        ls.config_service,
        "get_llm_runtime_profile",
        lambda user_id, profile_id: {
            "id": 1,
            "name": "system",
            "provider": "packy",
            "base_url": "https://system.example/v1",
            "api_key": "system-key",
            "model": "gpt-5.5",
            "timeout_seconds": 30,
            "max_retries": 0,
        },
    )
    monkeypatch.setattr(ls.config_service, "record_external_call_audit", lambda **kwargs: {"id": 2})
    monkeypatch.setattr(ls, "_record_llm_call", lambda **kwargs: {"id": 3})
    monkeypatch.setattr(ls, "maybe_capture_llm_raw", lambda **kwargs: captured.setdefault("capture", kwargs))

    ls.chat(LLMChatRequest(task_type="stock_analysis", prompt="研报", max_tokens=1300))

    raw_request = captured["capture"]["raw_request"]
    assert raw_request == captured["wire_body"]
    assert raw_request["max_tokens"] == 4096
    assert raw_request["max_tokens"] != 1300
    assert raw_request["thinking"] == {"type": "disabled"}
