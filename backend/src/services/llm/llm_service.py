from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

from sqlalchemy import text

from src.config.runtime_env import runtime_env_str
from src.domain.schemas import LLMChatRequest
from src.infrastructure.llm_client import LLMClient, LLMClientBudgetExceeded, LLMClientError, LLMResponse
from src.infrastructure.postgres import session_scope
from src.infrastructure.tenant_context import DB_ROLE_BYPASS, db_role_context
from src.services.llm.llm_raw_capture_service import maybe_capture_llm_raw
from src.services.ops import config_service
from src.services.ops.auth_service import CurrentUser

logger = logging.getLogger(__name__)


TASK_MODEL_ROUTER: dict[str, str] = {
    # task_type -> model 名称（在 packyapi 等中转站存在即可）。
    # 任意 key 不存在时回退到 settings.llm_model。
    # REPORT-LINE-SWITCH 钉④(定案 096cdac·2026-07-15):报告线主线=DeepSeek v4-pro(经
    # TASK_PROVIDER_OVERRIDE·下方);此处仅在 override env 缺、回落 System .env profile(Packy)
    # 时生效=**手动后备档 Grok-4.5**(同 Packy 通道同输入 3/3 证可用·墙在 gpt-5.5 这个模型
    # 非 Packy 通道)。gpt-5.5 退役:不达可用率·不再作后备(模型串按 Packy 实名·Codex 真核核)。
    "premarket_summary": "grok-4.5",
    "sector_digest": "grok-4.5",
}


def _resolve_model(task_type: str, payload_model: str | None) -> str | None:
    if payload_model:
        return payload_model
    return TASK_MODEL_ROUTER.get(task_type)


# task 级 provider 专线覆盖:命中 task 且 env 三件套全在 → 覆盖 LLMClient 的 base_url/api_key/model
# 并把 extra 透传进请求 body;env 缺任一 → 回落 System .env profile + log。metering/budget/logging 全保留。
TASK_PROVIDER_OVERRIDE: dict[str, dict[str, Any]] = {
    "concept_topic_merge": {
        # C-0c 归并走 DeepSeek 专线(deepseek-v4-flash·关思考·官方支持并发 2500);
        "base_url_env": "DEEPSEEK_BASE_URL",
        "api_key_env": "DEEPSEEK_API_KEY",
        "model_env": "DEEPSEEK_MODEL",
        "extra": {
            "thinking": {"type": "disabled"},  # 关思考:归并是结构化归组·不要思考链(降延迟/成本)
            # PASS2-FIX:JSON Output 模式(强制合法 JSON·治 pass-2 解析失败→退 pass-1 增殖);
            # DeepSeek 要求 prompt 里提到 JSON——prompt 侧已显式要求(concept_merger_service)。
            "response_format": {"type": "json_object"},
            # PASS2-FIX:C-0c 专用输出上限(LLMChatRequest schema 上限 8192 不够 pass-2 全候选;
            # v4-flash 输出支持 384K·extra 直塞 body 覆盖·仅 DeepSeek 专线生效)。
            "max_tokens": 65536,
        },
    },
    # C-1 证据确认两 task 同走 DeepSeek 专线(结构化判定·verdicts JSON 小输出 4096 够)。
    # REPORT-LINE-SWITCH(定案 096cdac·2026-07-15·替 2026-07-10「报告线不进 override 保 5.5」旧裁):
    # 报告线 sector_digest/premarket_summary 走 DeepSeek v4-pro 直连(下方两键·thinking disabled·
    # 4096;三门坐实:完整率 3/3 追平 5.5/保真三轮零无效 cite/延迟 24.7s)。gpt-5.5 不达可用率退场,
    # 后备档=Grok-4.5(TASK_MODEL_ROUTER·override env 缺回落时用)。stock_analysis 探针定档后
    # 入册(2026-07-15·下方键);stock_research workflow 已废弃拆除(2026-07-15 裁定·零生产消费)。
    "ir_record_confirm": {
        "base_url_env": "DEEPSEEK_BASE_URL",
        "api_key_env": "DEEPSEEK_API_KEY",
        "model_env": "DEEPSEEK_MODEL",
        "extra": {
            "thinking": {"type": "disabled"},
            "response_format": {"type": "json_object"},
            "max_tokens": 4096,
        },
    },
    "investor_qa_confirm": {
        "base_url_env": "DEEPSEEK_BASE_URL",
        "api_key_env": "DEEPSEEK_API_KEY",
        "model_env": "DEEPSEEK_MODEL",
        "extra": {
            "thinking": {"type": "disabled"},
            "response_format": {"type": "json_object"},
            "max_tokens": 4096,
        },
    },
    # C-4 ④:untagged 簇 → AUTO 主题提议(结构化聚类命名·同走专线·关思考·簇间独立可并发;
    # 单簇提议 JSON 小输出 4096 够)。
    "theme_auto_propose": {
        "base_url_env": "DEEPSEEK_BASE_URL",
        "api_key_env": "DEEPSEEK_API_KEY",
        "model_env": "DEEPSEEK_MODEL",
        "extra": {
            "thinking": {"type": "disabled"},
            "response_format": {"type": "json_object"},
            "max_tokens": 4096,
        },
    },
    # REPORT-LINE-SWITCH 钉①(定案 096cdac):报告线两 task 走 DeepSeek v4-pro 直连——
    # model 独立 env(DEEPSEEK_REPORT_MODEL·缺则 model_default=deepseek-v4-pro·报告线≠
    # 结构化线的 v4-flash);thinking 结构性排除(思考档吞输出预算零增益·定案);max_tokens
    # 4096(2500 截断=token 预算非能力上限·extra 覆盖调用方值)。sector_digest 输出 JSON
    # 带 response_format;premarket_summary 输出 Markdown 不带。
    "sector_digest": {
        "base_url_env": "DEEPSEEK_BASE_URL",
        "api_key_env": "DEEPSEEK_API_KEY",
        "model_env": "DEEPSEEK_REPORT_MODEL",
        "model_default": "deepseek-v4-pro",
        "extra": {
            "thinking": {"type": "disabled"},
            "response_format": {"type": "json_object"},
            "max_tokens": 4096,
        },
    },
    "premarket_summary": {
        "base_url_env": "DEEPSEEK_BASE_URL",
        "api_key_env": "DEEPSEEK_API_KEY",
        "model_env": "DEEPSEEK_REPORT_MODEL",
        "model_default": "deepseek-v4-pro",
        "extra": {
            "thinking": {"type": "disabled"},
            "max_tokens": 4096,
        },
    },
    # STOCK-ANALYSIS-SWITCH(探针定档 2026-07-15):个股研报走 DeepSeek v4-pro(同报告线
    # REPORT_MODEL env/model_default)——探针 v4-pro 审慎胜 v4-flash 过强判断;★max_tokens
    # 4096 治生产截断(调用侧 1300·探针 4/6 finish_reason=length·全文~3900·extra 覆盖调用方值;
    # 注意回落态 override env 缺→extra 不生效·调用侧 1300 复现截断,与 premarket_summary
    # 先例同边界)。Markdown 散文输出不带 response_format。
    "stock_analysis": {
        "base_url_env": "DEEPSEEK_BASE_URL",
        "api_key_env": "DEEPSEEK_API_KEY",
        "model_env": "DEEPSEEK_REPORT_MODEL",
        "model_default": "deepseek-v4-pro",
        "extra": {
            "thinking": {"type": "disabled"},
            "max_tokens": 4096,
        },
    },
}


def _resolve_provider_override(task_type: str) -> dict[str, Any] | None:
    spec = TASK_PROVIDER_OVERRIDE.get(task_type)
    if not spec:
        return None
    # ST-5 settings 收口:动态键名(spec 携带)走 runtime_env 通用读点
    base_url = runtime_env_str(str(spec["base_url_env"])) or ""
    api_key = runtime_env_str(str(spec["api_key_env"])) or ""
    # REPORT-LINE-SWITCH 钉①:spec 可带 model_default——model env 缺时用静态默认(报告线
    # v4-pro 不必新配 env 即生效);base/key 仍必须 env 在(缺则回落 System profile)。
    model = runtime_env_str(str(spec["model_env"])) or str(spec.get("model_default") or "")
    if not (base_url and api_key and model):
        missing = [
            env_key
            for env_key in (spec["base_url_env"], spec["api_key_env"], spec["model_env"])
            if not runtime_env_str(str(env_key))
        ]
        logger.warning("task %s provider override env 不全(缺 %s)——回落 System profile", task_type, ",".join(map(str, missing)))
        return None
    return {"base_url": base_url, "api_key": api_key, "model": model, "extra": spec.get("extra")}


PROMPT_TEMPLATES: dict[str, dict[str, str]] = {
    "general_chat": {
        "system": "你是一个严谨的 A 股投研助手，输出条理化、可追溯、保守稳健的分析。",
    },
    "premarket_summary": {
        "system": (
            "你是一名 A 股盘前分析助手。请基于持仓、行情、新闻给出当日盘前简报："
            "1) 全球与 A 股市场环境；2) 持仓概览；3) 风险提醒；4) 操作建议。"
            "请使用 Markdown，控制在 600 字以内，不得编造数据，未知项写 N/A。"
            # REPORT-LINE-SWITCH 钉③a(保真守卫·2026-07-15):防实体幻觉/确定性升级(抽审曾见「GPT-5.6」类编造)
            "未经输入确认的措辞不得升级确定性（输入为传闻/拟/预期就不得写成已发生/将发生）；"
            "不得出现输入之外的公司、产品、型号等实体名。"
            # PREMARKET-DATE-SEMANTICS ⑤(2026-07-16 红线·双保险):输入侧已标双 as-of·
            # 此处再钉表述口径(report 136 把 07-15 昨收写成「今日强势」实锤)。
            "输入标注的行情数据截至日（market_data_as_of）早于报告日：该日期及之前的行情、"
            "涨跌幅、强势股表现必须以「昨日」「上一交易日」表述，禁止写成「今日涨停」"
            "「今日强势」「今日爆发」等（报告生成于盘前，当日尚未开盘）。"
        ),
    },
    "concept_topic_merge": {
        # C-0c:概念板块簇 → 投研 topic 归并(pass-1 批内聚类 / pass-2 跨批归并共用)
        "system": (
            "你是 A 股产业链主题归并助手。输入是概念板块簇列表(含种子成分数与样本成员),"
            "任务是把同义/同产业链主题的板块簇归组为投研 topic 并规范命名。规则:"
            "1) 上下文给出的已有 topic 不重造——属于已有主题的簇填 merge_into_existing;"
            "2) topic 命名用简洁产业链主题名(如 光模块/人形机器人),不带「概念/板块/产业链」尾缀;"
            "3) 每个 topic 给一句话 description 与 sector_hints(只能用给定的 12 个赛道 key);"
            "4) member_count 是种子集删失样本计数,票数少不代表板块小,不要据此丢弃;"
            "5) 不确定的簇宁可单独成 topic,不要强行合并;boards 只能引用输入里的簇名,不得编造。"
            "只返回 JSON:{\"topics\":[{\"topic\":\"...\",\"description\":\"...\","
            "\"sector_hints\":[\"...\"],\"boards\":[\"簇名\"],\"merge_into_existing\":null,"
            "\"confidence\":0.0}]}"
        ),
    },
}


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _record_llm_call(
    *,
    family_id: int | None,
    user_id: int | None,
    provider: str | None,
    model: str | None,
    task_type: str,
    prompt_hash: str | None,
    response_hash: str | None,
    prompt_tokens: int | None,
    completion_tokens: int | None,
    total_tokens: int | None,
    latency_ms: int | None,
    status: str,
    error_message: str | None,
) -> dict[str, Any] | None:
    with session_scope() as session:
        row = session.execute(
            text(
                """
            INSERT INTO llm_calls (
                family_id, user_id, provider, model, task_type,
                prompt_hash, response_hash, prompt_tokens, completion_tokens, total_tokens,
                latency_ms, status, error_message
            )
            VALUES (
                :family_id, :user_id, :provider, :model, :task_type,
                :prompt_hash, :response_hash, :prompt_tokens, :completion_tokens, :total_tokens,
                :latency_ms, :status, :error_message
            )
            RETURNING *
            """,
            ),
            {
                "family_id": family_id,
                "user_id": user_id,
                "provider": provider,
                "model": model,
                "task_type": task_type,
                "prompt_hash": prompt_hash,
                "response_hash": response_hash,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": total_tokens,
                "latency_ms": latency_ms,
                "status": status,
                "error_message": error_message,
            },
        ).mappings().one_or_none()
    return dict(row) if row else None


def _resolve_messages(payload: LLMChatRequest) -> list[dict[str, str]]:
    task_type = payload.task_type or "general_chat"
    template = PROMPT_TEMPLATES.get(task_type) or PROMPT_TEMPLATES["general_chat"]
    messages: list[dict[str, str]] = []
    system_prompt = payload.system or template.get("system")
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    if payload.messages:
        messages.extend([m.model_dump() if hasattr(m, "model_dump") else dict(m) for m in payload.messages])
    elif payload.prompt:
        messages.append({"role": "user", "content": payload.prompt})
    else:
        raise ValueError("messages 或 prompt 至少需要提供一个")
    return messages


def chat(payload: LLMChatRequest) -> dict[str, Any]:
    messages = _resolve_messages(payload)
    prompt_text = json.dumps(messages, ensure_ascii=False)
    prompt_hash = _hash(prompt_text)
    task_type = payload.task_type or "general_chat"

    chosen_model = _resolve_model(task_type, payload.model)
    runtime_profile = config_service.get_llm_runtime_profile(payload.user_id, payload.llm_profile_id)
    if not runtime_profile:
        message = "当前用户未配置可用 LLM Profile，请在设置页配置后再运行 LLM 分析"
        config_service.record_external_call_audit(
            user_id=payload.user_id,
            provider=None,
            profile_id=None,
            task_type=task_type,
            model=payload.model,
            status="CONFIG_ERROR",
            error_class="LLM_PROFILE_MISSING",
            error_message=message,
            metadata={"prompt_hash": prompt_hash, "requested_profile_id": payload.llm_profile_id},
        )
        _record_llm_call(
            family_id=payload.family_id,
            user_id=payload.user_id,
            provider=None,
            model=payload.model,
            task_type=task_type,
            prompt_hash=prompt_hash,
            response_hash=None,
            prompt_tokens=None,
            completion_tokens=None,
            total_tokens=None,
            latency_ms=None,
            status="CONFIG_ERROR",
            error_message=message,
        )
        raise LLMClientError(message)
    override = _resolve_provider_override(task_type)  # 专线覆盖(env 全在才生效);metering/审计流保留
    if override:
        chosen_model = str(override["model"])
    else:
        chosen_model = chosen_model or runtime_profile["model"]
    try:
        client = LLMClient(
            base_url=str(override["base_url"]) if override else runtime_profile["base_url"],
            api_key=str(override["api_key"]) if override else runtime_profile["api_key"],
            model=chosen_model,
            timeout=int(runtime_profile["timeout_seconds"]),
            max_retries=int(runtime_profile["max_retries"]),
        )
    except LLMClientError as exc:
        config_service.record_external_call_audit(
            user_id=payload.user_id,
            provider=runtime_profile.get("provider"),
            profile_id=runtime_profile.get("id"),
            task_type=task_type,
            model=chosen_model,
            status="CONFIG_ERROR",
            error_class=type(exc).__name__,
            error_message=str(exc),
            metadata={"prompt_hash": prompt_hash, "requested_profile_id": payload.llm_profile_id},
        )
        _record_llm_call(
            family_id=payload.family_id,
            user_id=payload.user_id,
            provider=None,
            model=payload.model,
            task_type=task_type,
            prompt_hash=prompt_hash,
            response_hash=None,
            prompt_tokens=None,
            completion_tokens=None,
            total_tokens=None,
            latency_ms=None,
            status="CONFIG_ERROR",
            error_message=str(exc),
        )
        raise

    try:
        result: LLMResponse = client.chat(
            messages=messages,
            model=chosen_model,
            temperature=payload.temperature,
            max_tokens=payload.max_tokens,
            extra=(override or {}).get("extra"),  # 专线附加 body(如 DeepSeek thinking:disabled)
            metering_context={
                "feature": task_type,
                "task_type": task_type,
                "user_id": payload.user_id,
                "metadata": {
                    "family_id": payload.family_id,
                    "llm_profile_id": payload.llm_profile_id,
                    "prompt_hash": prompt_hash,
                },
            },
        )
    except LLMClientBudgetExceeded as exc:
        degraded_reason = str(exc)
        config_service.record_external_call_audit(
            user_id=payload.user_id,
            provider=runtime_profile.get("provider") or client.provider,
            profile_id=runtime_profile.get("id"),
            task_type=task_type,
            model=chosen_model or client.model,
            status="BUDGET_EXCEEDED",
            error_class=type(exc).__name__,
            error_message=degraded_reason,
            metadata={"prompt_hash": prompt_hash, "requested_profile_id": payload.llm_profile_id},
        )
        audit = _record_llm_call(
            family_id=payload.family_id,
            user_id=payload.user_id,
            provider=client.provider,
            model=chosen_model or client.model,
            task_type=task_type,
            prompt_hash=prompt_hash,
            response_hash=None,
            prompt_tokens=None,
            completion_tokens=None,
            total_tokens=None,
            latency_ms=None,
            status="BUDGET_EXCEEDED",
            error_message=degraded_reason[:500],
        )
        return {
            "content": None,
            "model": chosen_model or client.model,
            "provider": client.provider,
            "usage": {},
            "latency_ms": None,
            "task_type": task_type,
            "audit_id": (audit or {}).get("id"),
            "external_audit_id": None,
            "profile_id": runtime_profile.get("id"),
            "profile_name": runtime_profile.get("name"),
            "llm_degraded": True,
            "degraded_reason": degraded_reason,
        }
    except LLMClientError as exc:
        config_service.record_external_call_audit(
            user_id=payload.user_id,
            provider=runtime_profile.get("provider") or client.provider,
            profile_id=runtime_profile.get("id"),
            task_type=task_type,
            model=chosen_model or client.model,
            status="FAILED",
            error_class=type(exc).__name__,
            error_message=str(exc),
            metadata={"prompt_hash": prompt_hash, "requested_profile_id": payload.llm_profile_id},
        )
        # 回炉②(2026-07-14):失败也把 usage 带出——空输出/终失败异常(LLMResponsesEmptyOutput)
        # 携最后一次 usage,llm_calls 失败行 token 不再 NULL(费用真实发生·计量完整);
        # 无 usage 的异常(HTTP/预算)仍 None(不臆造)。
        exc_usage = getattr(exc, "usage", None) or {}
        _record_llm_call(
            family_id=payload.family_id,
            user_id=payload.user_id,
            provider=client.provider,
            model=chosen_model or client.model,
            task_type=task_type,
            prompt_hash=prompt_hash,
            response_hash=None,
            prompt_tokens=exc_usage.get("prompt_tokens"),
            completion_tokens=exc_usage.get("completion_tokens"),
            total_tokens=exc_usage.get("total_tokens"),
            latency_ms=None,
            status="FAILED",
            error_message=str(exc)[:500],
        )
        raise

    usage = result.usage or {}
    external_audit = config_service.record_external_call_audit(
        user_id=payload.user_id,
        provider=runtime_profile.get("provider") or result.provider,
        profile_id=runtime_profile.get("id"),
        task_type=task_type,
        model=result.model,
        status="OK",
        latency_ms=result.latency_ms,
        prompt_tokens=usage.get("prompt_tokens"),
        completion_tokens=usage.get("completion_tokens"),
        total_tokens=usage.get("total_tokens"),
        metadata={
            "prompt_hash": prompt_hash,
            "response_hash": _hash(result.content) if result.content else None,
            "requested_profile_id": payload.llm_profile_id,
            "resolved_profile_id": runtime_profile.get("id"),
        },
    )
    response_hash = _hash(result.content) if result.content else None
    audit = _record_llm_call(
        family_id=payload.family_id,
        user_id=payload.user_id,
        provider=result.provider,
        model=result.model,
        task_type=task_type,
        prompt_hash=prompt_hash,
        response_hash=response_hash,
        prompt_tokens=usage.get("prompt_tokens"),
        completion_tokens=usage.get("completion_tokens"),
        total_tokens=usage.get("total_tokens"),
        latency_ms=result.latency_ms,
        status="OK",
        error_message=None,
    )
    # O-C RAWCAP(2026-07-14):承重原文取证——门控 + actor 入队(热路径零同步写);
    # best-effort 恒不上抛(入队失败 log+计数·经 system_health 数据态信号可见)。
    maybe_capture_llm_raw(
        llm_call_id=(audit or {}).get("id"),
        task_type=task_type,
        model=result.model,
        feature=task_type,
        user_id=payload.user_id,
        prompt_hash=prompt_hash,
        response_hash=response_hash,
        # RAWCAP-WIRE-EXACT:消费 LLMClient 在 body.update(extra) 后的终态发送快照；
        # getattr 空字典仅兼容 unit fake，生产 LLMResponse 恒带 wire_request，不再按调用侧重建。
        raw_request=getattr(result, "wire_request", {}),
        raw_response=result.raw,
    )
    return {
        "content": result.content,
        "model": result.model,
        "provider": result.provider,
        "usage": usage,
        "latency_ms": result.latency_ms,
        "task_type": task_type,
        "audit_id": (audit or {}).get("id"),
        "external_audit_id": (external_audit or {}).get("id"),
        "profile_id": runtime_profile.get("id"),
        "profile_name": runtime_profile.get("name"),
    }


def list_llm_calls(
    limit: int = 50,
    task_type: str | None = None,
    status: str | None = None,
    user: CurrentUser | None = None,
    include_all_users: bool = False,
) -> list[dict[str, Any]]:
    if user is not None:
        return config_service.list_external_call_audits(
            user_id=user.id,
            limit=limit,
            task_type=task_type,
            status=status,
            include_all_users=user.is_admin,
        )
    if not include_all_users:
        raise ValueError("user is required unless include_all_users=True")
    where: list[str] = []
    params: dict[str, Any] = {"limit": int(limit)}
    if task_type:
        where.append("task_type = :task_type")
        params["task_type"] = task_type
    if status:
        where.append("status = :status")
        params["status"] = status
    sql = "SELECT * FROM llm_calls"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT :limit"
    with db_role_context(DB_ROLE_BYPASS):
        with session_scope() as session:
            rows = session.execute(text(sql), params).mappings().all()
    return [dict(row) for row in rows]
