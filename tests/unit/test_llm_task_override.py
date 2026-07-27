"""改 A · llm_service TASK_PROVIDER_OVERRIDE:concept_topic_merge 走 DeepSeek 专线(env 三件套全在
才生效)·extra 透传 thinking:disabled 进请求 body;env 缺任一 → 回落 System profile + log;
其它 task 不受影响。mock LLMClient·无网(真 DeepSeek 调用归 Codex)。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

import src.services.llm.llm_service as ls
from src.domain.schemas import LLMChatRequest

pytestmark = pytest.mark.unit

_ENV = {
    "DEEPSEEK_BASE_URL": "https://api.deepseek.com/v1",
    "DEEPSEEK_API_KEY": "sk-dp",
    "DEEPSEEK_MODEL": "deepseek-v4-flash",
}


def _set_env(monkeypatch, **overrides):
    for key, value in {**_ENV, **overrides}.items():
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)


_EXPECTED_EXTRA = {
    "thinking": {"type": "disabled"},  # 关思考(官方 body 参·基座 extra 直塞)
    "response_format": {"type": "json_object"},  # PASS2-FIX:JSON Output 模式(治 pass-2 解析失败)
    "max_tokens": 65536,  # PASS2-FIX:C-0c 专用输出上限(> schema 8192·extra 覆盖 body)
}


def test_resolve_override_env_full(monkeypatch):
    _set_env(monkeypatch)
    assert ls._resolve_provider_override("concept_topic_merge") == {
        "base_url": "https://api.deepseek.com/v1",
        "api_key": "sk-dp",
        "model": "deepseek-v4-flash",
        "extra": _EXPECTED_EXTRA,
    }
    assert _EXPECTED_EXTRA["max_tokens"] > 8192  # 抬够(v4-flash 输出支持 384K)


def test_resolve_override_env_missing_or_other_task(monkeypatch):
    _set_env(monkeypatch, DEEPSEEK_MODEL=None)
    assert ls._resolve_provider_override("concept_topic_merge") is None  # env 缺任一 → 回落 + log
    _set_env(monkeypatch)
    assert ls._resolve_provider_override("general_chat") is None  # 未登记 task 不覆盖


_PROFILE = {
    "id": 1, "name": "sys", "provider": "packy",
    "base_url": "https://system.example/v1", "api_key": "sys-key",
    "model": "sys-model", "timeout_seconds": 30, "max_retries": 1,
}


def _wire_chat(monkeypatch):
    cap: dict = {}

    class FakeClient:
        def __init__(self, base_url=None, api_key=None, model=None, timeout=None, max_retries=None):
            cap["init"] = {"base_url": base_url, "api_key": api_key, "model": model}
            self.provider = "fake"
            self.model = model

        def chat(self, messages, model=None, temperature=None, max_tokens=None, extra=None, metering_context=None):
            cap["extra"] = extra
            cap["model"] = model
            return SimpleNamespace(content="ok", model=model, provider="fake", usage={}, latency_ms=1, raw={})

    monkeypatch.setattr(ls, "LLMClient", FakeClient)
    monkeypatch.setattr(ls, "_record_llm_call", lambda **kw: {"id": 1})
    monkeypatch.setattr(ls.config_service, "get_llm_runtime_profile", lambda user_id, profile_id: dict(_PROFILE))
    monkeypatch.setattr(ls.config_service, "record_external_call_audit", lambda **kw: {"id": 2})
    return cap


def test_chat_routes_concept_merge_to_deepseek_with_extra(monkeypatch):
    _set_env(monkeypatch)
    cap = _wire_chat(monkeypatch)
    out = ls.chat(LLMChatRequest(task_type="concept_topic_merge", prompt="归并这些板块"))
    assert cap["init"] == {"base_url": "https://api.deepseek.com/v1", "api_key": "sk-dp", "model": "deepseek-v4-flash"}
    assert cap["model"] == "deepseek-v4-flash"
    assert cap["extra"] == _EXPECTED_EXTRA  # response_format/max_tokens/thinking 全进 body
    assert out["content"] == "ok"  # metering/审计流保留(chat 正常返回 shape)


def test_chat_falls_back_to_system_profile_when_env_missing(monkeypatch):
    _set_env(monkeypatch, DEEPSEEK_API_KEY=None)
    cap = _wire_chat(monkeypatch)
    out = ls.chat(LLMChatRequest(task_type="concept_topic_merge", prompt="x"))
    assert cap["init"]["base_url"] == "https://system.example/v1" and cap["init"]["api_key"] == "sys-key"
    assert cap["model"] == "sys-model" and cap["extra"] is None
    assert out["content"] == "ok"


def test_chat_other_tasks_unaffected_by_deepseek_env(monkeypatch):
    _set_env(monkeypatch)
    cap = _wire_chat(monkeypatch)
    ls.chat(LLMChatRequest(task_type="general_chat", prompt="hi"))
    assert cap["init"]["base_url"] == "https://system.example/v1"
    assert cap["extra"] is None


def test_override_registry_closed_set_reports_now_in():
    # REPORT-LINE-SWITCH(096cdac·2026-07-15):报告线 sector_digest/premarket_summary 入 override
    # (DeepSeek v4-pro·5.5 退场);STOCK-ANALYSIS-SWITCH(探针定档·同日):stock_analysis 入册
    # (v4-pro 审慎胜 v4-flash·4096 治 1300 截断);stock_research 仍不进(dormant·先修输入结构)。
    # 闭集 7 键。
    assert set(ls.TASK_PROVIDER_OVERRIDE) == {
        "concept_topic_merge",
        "ir_record_confirm",
        "investor_qa_confirm",
        "theme_auto_propose",  # C-4:untagged 簇 → AUTO 主题提议
        "sector_digest",  # 报告线(REPORT-LINE-SWITCH 钉①)
        "premarket_summary",  # 报告线(同上)
        "stock_analysis",  # 个股研报(STOCK-ANALYSIS-SWITCH·探针定档)
    }  # 闭集
    for key in ("ir_record_confirm", "investor_qa_confirm", "theme_auto_propose"):
        extra = ls.TASK_PROVIDER_OVERRIDE[key]["extra"]
        assert extra == {"thinking": {"type": "disabled"}, "response_format": {"type": "json_object"}, "max_tokens": 4096}
        assert ls.TASK_PROVIDER_OVERRIDE[key]["base_url_env"] == "DEEPSEEK_BASE_URL"
    for key in ("sector_digest", "premarket_summary", "stock_analysis"):
        spec = ls.TASK_PROVIDER_OVERRIDE[key]
        assert spec["model_env"] == "DEEPSEEK_REPORT_MODEL"  # 报告线独立 model env(≠结构化线 v4-flash)
        assert spec["model_default"] == "deepseek-v4-pro"
        assert spec["extra"]["thinking"] == {"type": "disabled"}  # 思考档结构性排除(定案)
        assert spec["extra"]["max_tokens"] == 4096
    assert "response_format" in ls.TASK_PROVIDER_OVERRIDE["sector_digest"]["extra"]  # JSON 输出
    assert "response_format" not in ls.TASK_PROVIDER_OVERRIDE["premarket_summary"]["extra"]  # Markdown 输出
    assert "response_format" not in ls.TASK_PROVIDER_OVERRIDE["stock_analysis"]["extra"]  # Markdown 散文
    # 钉④后备档:override env 缺回落 System profile 时·报告线两 task 后备=Grok-4.5(5.5 退役)
    assert ls.TASK_MODEL_ROUTER["premarket_summary"] == "grok-4.5"
    assert ls.TASK_MODEL_ROUTER["sector_digest"] == "grok-4.5"
