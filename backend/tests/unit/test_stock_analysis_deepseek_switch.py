"""STOCK-ANALYSIS-SWITCH(探针定档 2026-07-15):个股研报切 DeepSeek v4-pro。

探针:v4-pro 审慎胜 v4-flash 过强判断;生产 max_tokens=1300 截断(4/6 finish_reason=length·
全文~3900)→ override extra 4096 覆盖调用方值。报告线通用契约四条继承:保真守卫/
O-A 空正文护栏(chat 协议基座全局·自动继承)/O-C 白名单/输入预算 32k(C 车已给)。
mock LLMClient/HTTP·无网(真跑 v4-pro 归 Codex-DB)。"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import src.infrastructure.llm_client as lc
import src.services.llm.llm_service as ls
from src.config.llm_raw_capture_config import LLM_RAW_CAPTURE_TASK_TYPES
from src.domain.schemas import LLMChatRequest
from src.workflows.stock_analysis.prompt_budget import (
    STOCK_ANALYSIS_PROMPT_TOKEN_BUDGET,
    STOCK_ANALYSIS_SYSTEM_PROMPT,
)

pytestmark = pytest.mark.unit

_ENV = {
    "DEEPSEEK_BASE_URL": "https://api.deepseek.com/v1",
    "DEEPSEEK_API_KEY": "sk-dp",
}

_PROFILE = {
    "id": 1, "name": "sys", "provider": "packy",
    "base_url": "https://system.example/v1", "api_key": "sys-key",
    "model": "sys-model", "timeout_seconds": 30, "max_retries": 1,
}


def _wire_chat(monkeypatch):
    for key, value in _ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("DEEPSEEK_REPORT_MODEL", raising=False)  # 缺 → model_default 生效
    cap: dict = {}

    class FakeClient:
        def __init__(self, base_url=None, api_key=None, model=None, timeout=None, max_retries=None):
            cap["init"] = {"base_url": base_url, "api_key": api_key, "model": model}
            self.provider = "fake"
            self.model = model

        def chat(self, messages, model=None, temperature=None, max_tokens=None, extra=None, metering_context=None):
            cap["model"] = model
            cap["max_tokens"] = max_tokens
            cap["extra"] = extra
            return SimpleNamespace(content="ok", model=model, provider="fake", usage={}, latency_ms=1, raw={})

    monkeypatch.setattr(ls, "LLMClient", FakeClient)
    monkeypatch.setattr(ls, "_record_llm_call", lambda **kw: {"id": 1})
    monkeypatch.setattr(ls.config_service, "get_llm_runtime_profile", lambda user_id, profile_id: dict(_PROFILE))
    monkeypatch.setattr(ls.config_service, "record_external_call_audit", lambda **kw: {"id": 2})
    return cap


# ─────────────── ① override 路由:DeepSeek v4-pro + 4096 + 无 response_format ───────────────
def test_chat_routes_stock_analysis_to_deepseek_v4_pro(monkeypatch):
    cap = _wire_chat(monkeypatch)
    out = ls.chat(LLMChatRequest(task_type="stock_analysis", prompt="研报", max_tokens=1300))
    assert cap["init"] == {"base_url": "https://api.deepseek.com/v1", "api_key": "sk-dp", "model": "deepseek-v4-pro"}
    assert cap["model"] == "deepseek-v4-pro"  # REPORT_MODEL env 缺 → model_default(同报告线)
    assert cap["extra"]["thinking"] == {"type": "disabled"}
    assert cap["extra"]["max_tokens"] == 4096  # ★治 1300 截断(extra 覆盖调用方值)
    assert "response_format" not in cap["extra"]  # Markdown 散文·不带 JSON 模式
    assert out["content"] == "ok"


def test_extra_max_tokens_wins_over_caller_1300_in_body(monkeypatch):
    """覆盖语义真验:LLMClient.chat body 组装 body.update(extra) 后置 → 4096 赢调用侧 1300。"""
    cap: dict = {}

    class FakeHttp:
        def request(self, method, url, *, headers=None, data=None, timeout=None, retries=0):
            cap["body"] = json.loads(data)
            reply = {"model": "deepseek-v4-pro",
                     "choices": [{"index": 0, "message": {"role": "assistant", "content": "全文"}}],
                     "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}
            return SimpleNamespace(text=lambda *a, **kw: json.dumps(reply))

    monkeypatch.setattr(lc, "get_shared_http_client", lambda: FakeHttp())
    monkeypatch.setattr(lc, "check_llm_budget", lambda **kw: {"allowed": True})
    monkeypatch.setattr(lc, "_record_usage_safely", lambda **kw: None)
    client = lc.LLMClient(base_url="https://api.deepseek.com/v1", api_key="sk-dp", model="deepseek-v4-pro")
    result = client.chat(
        messages=[{"role": "user", "content": "x"}],
        max_tokens=1300,
        extra={"thinking": {"type": "disabled"}, "max_tokens": 4096},
    )
    assert cap["body"]["max_tokens"] == 4096  # extra 覆盖调用方 1300
    assert cap["body"]["thinking"] == {"type": "disabled"}
    assert "response_format" not in cap["body"]
    assert result.content == "全文"


# ─────────────── ② 报告线通用契约四条继承 ───────────────
def test_rawcap_whitelist_includes_stock_analysis():
    # O-C 白名单闭集五键(default·env_csv 可运行时覆写):stock_analysis 随切入册(抽审可复盘)
    assert LLM_RAW_CAPTURE_TASK_TYPES == frozenset(
        {"sector_digest", "premarket_summary", "stock_analysis", "investor_qa_confirm", "ir_record_confirm"}
    )


def test_system_prompt_carries_fidelity_guard():
    # 保真守卫(premarket 钉③a 同款):确定性不升级 + 输入集外实体禁出
    assert "不得升级确定性" in STOCK_ANALYSIS_SYSTEM_PROMPT
    assert "不得出现输入之外的公司、产品、型号等实体名" in STOCK_ANALYSIS_SYSTEM_PROMPT


def test_system_prompt_carries_guard_v2():
    # GUARD-V2(抽审两处升级封口):a. MA 静态位置禁时序穿越推断;b. 分项禁统一方向概括
    assert "禁止据此推断金叉、死叉等时序穿越事件" in STOCK_ANALYSIS_SYSTEM_PROMPT
    assert "输入不含前一日关系" in STOCK_ANALYSIS_SYSTEM_PROMPT
    assert "分别如实陈述" in STOCK_ANALYSIS_SYSTEM_PROMPT
    assert "禁止将符号不同的分项概括为统一方向" in STOCK_ANALYSIS_SYSTEM_PROMPT


def test_input_token_budget_32k_still_pinned():
    # C 车已给:总输入预算 32k(prompt_builder finalize 接线);本车只钉常量防回退
    assert STOCK_ANALYSIS_PROMPT_TOKEN_BUDGET == 32_000


def test_llm_node_wiring_task_type_and_caller_max_tokens():
    """调用侧接线:task_type='stock_analysis'(路由生效前提)。调用侧 max_tokens=1300 留守
    (对齐 premarket 先例·专线 extra 覆盖;回落态 override env 缺时 1300 复现截断=已知边界)。"""
    import inspect

    import src.workflows.stock_analysis.llm as node

    src_text = inspect.getsource(node.llm_summarize_node)
    assert 'task_type="stock_analysis"' in src_text
    assert "max_tokens=1300" in src_text
