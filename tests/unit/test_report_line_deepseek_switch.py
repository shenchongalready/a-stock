"""REPORT-LINE-SWITCH(定案 096cdac·2026-07-15):报告线切 DeepSeek v4-pro 五钉——
①路由(闭集 6 键测另守·此处测 resolve)②空正文护栏 ③保真守卫 prompt+O-C 白名单 ④后备档 Grok。
立论:墙在 gpt-5.5 这个模型(Grok 同 Packy 通道同输入 3/3 证伪『墙在 Packy』),DeepSeek 直连纯净可控。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import src.infrastructure.llm_client as lc
import src.services.llm.llm_service as ls
from src.config.llm_raw_capture_config import LLM_RAW_CAPTURE_TASK_TYPES
from src.services.report.sector_digest_service import _SYSTEM_PROMPT

pytestmark = pytest.mark.unit


# ---- 钉① resolve:model_default 生效/回落语义 --------------------------------

def _env(monkeypatch: pytest.MonkeyPatch, values: dict) -> None:
    monkeypatch.setattr(ls, "runtime_env_str", lambda key: values.get(key, ""))


def test_report_override_resolves_with_model_default(monkeypatch: pytest.MonkeyPatch) -> None:
    _env(monkeypatch, {"DEEPSEEK_BASE_URL": "https://ds.example/v1", "DEEPSEEK_API_KEY": "sk-ds"})
    out = ls._resolve_provider_override("sector_digest")
    assert out is not None
    assert out["model"] == "deepseek-v4-pro"  # model env 缺 → model_default 生效(不必新配 env)
    assert out["extra"]["max_tokens"] == 4096


def test_report_override_env_model_wins_over_default(monkeypatch: pytest.MonkeyPatch) -> None:
    _env(monkeypatch, {"DEEPSEEK_BASE_URL": "https://ds.example/v1", "DEEPSEEK_API_KEY": "sk-ds", "DEEPSEEK_REPORT_MODEL": "deepseek-v4-pro-2"})
    out = ls._resolve_provider_override("premarket_summary")
    assert out is not None and out["model"] == "deepseek-v4-pro-2"


def test_report_override_falls_back_when_base_or_key_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    _env(monkeypatch, {"DEEPSEEK_BASE_URL": "https://ds.example/v1"})  # key 缺
    assert ls._resolve_provider_override("sector_digest") is None  # 回落 System profile(钉④后备档 Grok)


# ---- 钉② 空正文护栏(chat 协议) ----------------------------------------------

def test_chat_empty_content_raises_not_silent(monkeypatch: pytest.MonkeyPatch) -> None:
    empty_body = {"model": "grok-4.5", "choices": [{"index": 0, "message": {"role": "assistant", "content": ""}}], "usage": {}}

    def fake_request(method, url, headers=None, data=None, timeout=None, retries=0):
        return SimpleNamespace(text=lambda *a, **k: json.dumps(empty_body))

    monkeypatch.setattr(lc, "get_shared_http_client", lambda: SimpleNamespace(request=fake_request))
    monkeypatch.setattr(lc, "check_llm_budget", lambda **kw: {"allowed": True})
    monkeypatch.setattr(lc, "record_llm_usage", lambda **kw: None)
    client = lc.LLMClient(base_url="https://relay.example/v1", api_key="sk", model="grok-4.5", timeout=5, max_retries=0)
    with pytest.raises(lc.LLMClientError, match="空正文"):
        client.chat([{"role": "user", "content": "x"}])  # 空正文绝不当正常返回=消费层走 degraded(O-A 诚实态)


# ---- 钉③ 保真守卫 -----------------------------------------------------------

def test_fidelity_guard_in_both_report_prompts() -> None:
    premarket_system = ls.PROMPT_TEMPLATES["premarket_summary"]["system"]
    for prompt in (_SYSTEM_PROMPT, premarket_system):
        assert "不得升级确定性" in prompt  # (a) 未确认措辞不升级
        assert "输入之外" in prompt and "实体" in prompt  # (a) 不出输入集外实体(「GPT-5.6」类)


def test_premarket_summary_in_rawcap_whitelist_default() -> None:
    # (b) O-C 原文留证覆盖全报告线(sector_digest 已在·premarket_summary 本车入册)
    assert "premarket_summary" in LLM_RAW_CAPTURE_TASK_TYPES
    assert "sector_digest" in LLM_RAW_CAPTURE_TASK_TYPES