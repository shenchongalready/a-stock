from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import Any

from src.config.llm_protocol_config import resolve_llm_protocol
from src.config.settings import settings
from src.infrastructure.http_client import HttpClientError, get_shared_http_client
from src.infrastructure.llm_usage_meter import (
    STATUS_BUDGET_EXCEEDED,
    STATUS_FAILED,
    STATUS_OK,
    check_llm_budget,
    record_llm_usage,
)


logger = logging.getLogger(__name__)


class LLMClientError(RuntimeError):
    pass


class LLMClientBudgetExceeded(LLMClientError):
    pass


class LLMResponsesEmptyOutput(LLMClientError):
    """回炉①(2026-07-14):Responses API 间歇空输出(output=[]/无 output_text)=可重试信号
    (Packy 上游不稳·非硬失败·仅 responses 路);携 usage/raw 供失败行计量(回炉②·
    每次真实调用已产生费用·token 不再 NULL)。"""

    def __init__(self, message: str, *, usage: dict[str, Any] | None = None, raw: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.usage = usage or {}
        self.raw = raw or {}


@dataclass
class LLMResponse:
    content: str
    model: str
    provider: str
    usage: dict[str, Any]
    latency_ms: int
    raw: dict[str, Any]
    wire_request: dict[str, Any]


class LLMClient:
    """OpenAI-compatible chat completion client.

    支持任意 OpenAI 兼容的中转站，例如 https://www.packyapi.com/v1。
    HTTP 调用复用统一 HTTP 基座，保持可选 httpx 连接复用与 urllib fallback。
    """

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout: int | None = None,
        max_retries: int | None = None,
    ) -> None:
        self.base_url = (base_url if base_url is not None else settings.llm_base_url).rstrip("/")
        self.api_key = api_key if api_key is not None else settings.llm_api_key
        self.model = model if model is not None else settings.llm_model
        self.timeout = timeout if timeout is not None else settings.llm_timeout_seconds
        self.max_retries = max_retries if max_retries is not None else settings.llm_max_retries
        if not self.base_url:
            raise LLMClientError("缺少 LLM_BASE_URL，请在环境变量或 .env 中配置")
        if not self.api_key:
            raise LLMClientError("缺少 LLM_API_KEY，请在环境变量或 .env 中配置")
        if not self.model:
            raise LLMClientError("缺少 LLM_MODEL，请在环境变量或 .env 中配置")

    @property
    def provider(self) -> str:
        try:
            from urllib.parse import urlparse

            return urlparse(self.base_url).hostname or self.base_url
        except Exception:
            return self.base_url

    def _parse_response(self, raw_text: str, fallback_model: str) -> tuple[str, dict[str, Any], dict[str, Any]]:
        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError:
            data = self._parse_sse_response(raw_text, fallback_model)

        choices = data.get("choices") or []
        if not choices:
            raise LLMClientError(f"LLM 返回缺少 choices: {raw_text[:300]}")
        message = choices[0].get("message") or {}
        content = message.get("content") or ""
        # REPORT-LINE-SWITCH 钉②(2026-07-15):空正文护栏——任何 provider 返回空正文都不当
        # 正常结果放行(思考档空正文=活样本·固化兜将来任何 provider 抽风);消费层(报告线)
        # 经既有 LLM 失败 → degraded 径 = O-A 诚实态,绝不把空/截断当简报出。截断(finish_reason
        # =length)有正文的情况由消费层解析失败 → degraded 覆盖。responses 路另有 EmptyOutput 重试。
        if not content.strip():
            raise LLMClientError(f"LLM 返回空正文(空/截断护栏): {raw_text[:300]}")
        return content, data.get("usage") or {}, data

    def _parse_responses_response(self, raw_text: str, fallback_model: str) -> tuple[str, dict[str, Any], dict[str, Any]]:
        """LLM-GPT55-PROTOCOL(2026-07-14):/v1/responses 响应解析——content 取 output_text
        便捷字段或 output[].content[](type=output_text 的 text·或直挂 output_text 键);
        usage 归一化 input/output/total_tokens → 标准 {prompt,completion,total}_tokens
        (metering/audit 下游读标准键无感),cached_tokens 可选随附;raw 存整包(O-C RAWCAP 复用)。"""
        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise LLMClientError(f"Responses API 返回非 JSON: {raw_text[:300]}") from exc
        # 回炉②(2026-07-14):usage 先提后判——空输出/失败也把 usage 带出(费用真实发生·计量完整)
        raw_usage = data.get("usage") or {}
        usage: dict[str, Any] = {
            "prompt_tokens": raw_usage.get("input_tokens"),
            "completion_tokens": raw_usage.get("output_tokens"),
            "total_tokens": raw_usage.get("total_tokens"),
        }
        cached = (raw_usage.get("input_tokens_details") or {}).get("cached_tokens")
        if cached is not None:
            usage["cached_tokens"] = cached
        content = str(data.get("output_text") or "")
        if not content:
            pieces: list[str] = []
            for item in data.get("output") or []:
                if not isinstance(item, dict):
                    continue
                for part in item.get("content") or []:
                    if not isinstance(part, dict):
                        continue
                    if part.get("output_text"):
                        pieces.append(str(part["output_text"]))
                    elif part.get("type") == "output_text" and part.get("text"):
                        pieces.append(str(part["text"]))
            content = "".join(pieces)
        if not content:
            raise LLMResponsesEmptyOutput(
                f"Responses API 返回空输出: {raw_text[:300]}", usage=usage, raw=data
            )
        return content, usage, data

    def _parse_sse_response(self, raw_text: str, fallback_model: str) -> dict[str, Any]:
        chunks: list[str] = []
        model = fallback_model
        usage: dict[str, Any] = {}
        last_chunk: dict[str, Any] | None = None

        for raw_line in raw_text.splitlines():
            line = raw_line.strip()
            if not line or line.startswith(":"):
                continue
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if not payload or payload == "[DONE]":
                continue
            try:
                chunk = json.loads(payload)
            except json.JSONDecodeError:
                continue
            last_chunk = chunk
            model = chunk.get("model") or model
            if chunk.get("usage"):
                usage = chunk["usage"]
            for choice in chunk.get("choices") or []:
                delta = choice.get("delta") or {}
                message = choice.get("message") or {}
                piece = delta.get("content")
                if piece is None:
                    piece = message.get("content")
                if piece:
                    chunks.append(str(piece))

        content = "".join(chunks)
        if not content:
            raise LLMClientError(f"LLM 流式返回没有 content: {raw_text[:300]}")
        return {
            "id": (last_chunk or {}).get("id"),
            "object": "chat.completion",
            "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content}}],
            "usage": usage,
            "stream_chunks": len(chunks),
        }

    def chat(
        self,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.3,
        max_tokens: int | None = None,
        extra: dict[str, Any] | None = None,
        metering_context: dict[str, Any] | None = None,
    ) -> LLMResponse:
        selected_model = model or self.model
        # LLM-GPT55-PROTOCOL(2026-07-14):协议显式选(★不失败盲试)——gpt-5.x 族仅支持
        # /v1/responses(chat 被拒);按模型集判·System .env 模型可经 LLM_API_PROTOCOL 覆盖。
        protocol = resolve_llm_protocol(selected_model, env_model=settings.llm_model)
        if protocol == "responses":
            url = f"{self.base_url}/responses"
            body = {
                "model": selected_model,
                "input": messages,
            }
            # 增补 O(2026-07-14):gpt-5 拒非默认采样参数是**模型族级**、非协议级——responses 路
            # 同套 chat 路的 gpt-5 omit temperature 规则(responses 路模型现全是 gpt-5.x=等价于
            # 不传·用模型默认·报告线无碍;传了极可能同 chat 一样 400)。
            if temperature is not None and not str(selected_model).lower().startswith("gpt-5"):
                body["temperature"] = temperature
            if max_tokens is not None:
                body["max_output_tokens"] = max_tokens
        else:
            url = f"{self.base_url}/chat/completions"
            body = {
                "model": selected_model,
                "messages": messages,
            }
            # Some OpenAI-compatible GPT-5 routes reject non-default sampling params.
            # Omitting temperature keeps the request compatible with those channels.
            if temperature is not None and not str(selected_model).lower().startswith("gpt-5"):
                body["temperature"] = temperature
            if max_tokens is not None:
                body["max_tokens"] = max_tokens
        if extra:
            body.update(extra)

        budget = check_llm_budget(
            feature=(metering_context or {}).get("feature"),
            user_id=(metering_context or {}).get("user_id"),
        )
        if not budget.get("allowed", True):
            error = LLMClientBudgetExceeded(str(budget.get("reason") or "LLM budget exceeded"))
            context = dict(metering_context or {})
            metadata = dict(context.get("metadata") or {})
            metadata["budget"] = _json_safe_budget(budget)
            context["metadata"] = metadata
            _record_usage_safely(
                feature=context.get("feature"),
                provider=self.provider,
                model=body["model"],
                usage=None,
                status=STATUS_BUDGET_EXCEEDED,
                latency_ms=None,
                context=context,
                error=error,
            )
            raise error

        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        # RAWCAP-WIRE-EXACT(2026-07-15):以实际发送 payload 反解快照——此时 extra 已合并，
        # chat 路 max_tokens / responses 路 max_output_tokens 与 wire 完全一致；API key 只在
        # header，不进入本快照。
        wire_request = json.loads(payload.decode("utf-8"))
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json, text/event-stream",
            "User-Agent": "AStockAssistant/0.1 LLMClient",
        }

        # 回炉①(2026-07-14):responses 路重试上限压 2(单次调用 ~52s·重试放大延迟不能高·
        # cap 不抬高 env 配置);chat 路不动。空输出经 LLMResponsesEmptyOutput 入此重试框架。
        retry_budget = min(self.max_retries, 2) if protocol == "responses" else self.max_retries
        last_error: Exception | None = None
        for attempt in range(retry_budget + 1):
            started = time.perf_counter()
            try:
                response = get_shared_http_client().request(
                    "POST",
                    url,
                    headers=headers,
                    data=payload,
                    timeout=float(self.timeout),
                    retries=0,
                )
                raw_text = response.text("utf-8", errors="replace")
                latency_ms = int((time.perf_counter() - started) * 1000)
            except HttpClientError as exc:
                if exc.status_code is not None:
                    detail = exc.body or ""
                    last_error = LLMClientError(f"LLM HTTP {exc.status_code}: {detail[:300]}")
                else:
                    last_error = LLMClientError(f"LLM 中转站不可达: {exc}")
            except Exception as exc:  # noqa: BLE001
                last_error = LLMClientError(f"LLM 调用异常: {exc}")
            else:
                try:
                    if protocol == "responses":
                        content, usage, data = self._parse_responses_response(raw_text, body["model"])
                    else:
                        content, usage, data = self._parse_response(raw_text, body["model"])
                except LLMResponsesEmptyOutput as exc:
                    # 回炉①:空输出=可重试信号(不 raise·落入重试循环);该次调用费用已发生 →
                    # 计量照记(FAILED+usage=回炉②·中间尝试不静默)。
                    _record_usage_safely(
                        feature=(metering_context or {}).get("feature"),
                        provider=self.provider,
                        model=body["model"],
                        usage=exc.usage or None,
                        status=STATUS_FAILED,
                        latency_ms=latency_ms,
                        context=metering_context,
                        error=exc,
                    )
                    last_error = exc
                except Exception as exc:
                    _record_usage_safely(
                        feature=(metering_context or {}).get("feature"),
                        provider=self.provider,
                        model=body["model"],
                        usage=None,
                        status=STATUS_FAILED,
                        latency_ms=latency_ms,
                        context=metering_context,
                        error=exc,
                    )
                    raise
                else:
                    _record_usage_safely(
                        feature=(metering_context or {}).get("feature"),
                        provider=self.provider,
                        model=data.get("model") or body["model"],
                        usage=usage,
                        status=STATUS_OK,
                        latency_ms=latency_ms,
                        context=metering_context,
                        error=None,
                    )
                    return LLMResponse(
                        content=content,
                        model=data.get("model") or body["model"],
                        provider=self.provider,
                        usage=usage,
                        latency_ms=latency_ms,
                        raw=data,
                        wire_request=wire_request,
                    )
            if attempt < retry_budget:
                time.sleep(min(2 ** attempt, 4))
        error = last_error or LLMClientError("LLM 调用失败")
        if not isinstance(error, LLMResponsesEmptyOutput):
            # 空输出径各尝试已逐条记 FAILED+usage(上方)——尾部不补记·防同调用双计
            _record_usage_safely(
                feature=(metering_context or {}).get("feature"),
                provider=self.provider,
                model=body["model"],
                usage=None,
                status=STATUS_FAILED,
                latency_ms=None,
                context=metering_context,
                error=error,
            )
        raise error


def _record_usage_safely(
    *,
    feature: str | None,
    provider: str | None,
    model: str | None,
    usage: dict[str, Any] | None,
    status: str,
    latency_ms: int | None,
    context: dict[str, Any] | None,
    error: Exception | None,
) -> None:
    try:
        record_llm_usage(
            feature=feature,
            provider=provider,
            model=model,
            usage=usage,
            status=status,
            latency_ms=latency_ms,
            context=context,
            error=error,
        )
    except Exception as exc:  # noqa: BLE001 - metering must never break LLM business calls
        logger.warning("llm usage metering failed: %s", exc)


def _json_safe_budget(budget: dict[str, Any]) -> dict[str, Any]:
    return {
        key: {sub_key: str(sub_value) for sub_key, sub_value in value.items()}
        if isinstance(value, dict)
        else value
        for key, value in budget.items()
    }
