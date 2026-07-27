"""LLM-GPT55-PROTOCOL(2026-07-14):LLM API 协议显式选择(★不失败盲试)。

gpt-5.5 仅支持 /v1/responses(探针证 200+质量A·chat 被拒)——协议按模型显式判:
- `LLM_RESPONSES_API_MODELS`:显式模型名或前缀集(默认 "gpt-5" 前缀=gpt-5.x 全族);
- `LLM_API_PROTOCOL`(default auto):对 System .env 模型(settings.llm_model)的显式覆盖
  (responses/chat);auto=按模型集判。专线模型(DeepSeek 等)不受覆盖影响、恒按模型集判。
"""

from __future__ import annotations

import os

from src.config.domain_env import env_csv

LLM_RESPONSES_API_MODELS = env_csv("LLM_RESPONSES_API_MODELS", ("gpt-5",))
LLM_API_PROTOCOL = (os.getenv("LLM_API_PROTOCOL") or "auto").strip().lower()


def thinking_disabled_extra(model: str | None) -> dict[str, dict[str, str]] | None:
    """仅给支持 `thinking` 请求参数的 DeepSeek 模型族显式关思考。"""
    name = str(model or "").strip().lower()
    if "deepseek" not in name:
        return None
    return {"thinking": {"type": "disabled"}}


def resolve_llm_protocol(model: str | None, *, env_model: str | None = None) -> str:
    """返回 "responses" 或 "chat"。env_model=System .env 的模型名(调用方传入·避免循环 import)。"""
    name = str(model or "").strip().lower()
    if (
        LLM_API_PROTOCOL in ("responses", "chat")
        and env_model is not None
        and name == str(env_model or "").strip().lower()
    ):
        return LLM_API_PROTOCOL
    for item in LLM_RESPONSES_API_MODELS:
        prefix = str(item).strip().lower()
        if prefix and (name == prefix or name.startswith(prefix)):
            return "responses"
    return "chat"
