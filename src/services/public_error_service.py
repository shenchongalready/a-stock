"""Safe public projection for non-TaskRun exception and degradation fields.

Raw exception details belong in the internal log only.  Public callers receive a
fixed category message and, only for a freshly captured exception or an already
canonical projection, an opaque correlation reference.
"""

from __future__ import annotations

import logging
import re
import secrets
from typing import Any


TRADE_JOURNAL_DISPATCH = "trade_journal_dispatch"
PREMARKET_LLM = "premarket_llm"
PREMARKET_SECTOR_LLM = "premarket_sector_llm"
PREMARKET_NODE = "premarket_node"
FUND_FLOW_SOURCE = "fund_flow_source"
FUND_FLOW_COVERAGE = "fund_flow_coverage"

_CATEGORY_MESSAGES = {
    TRADE_JOURNAL_DISPATCH: "任务派发失败，请稍后重试。",
    PREMARKET_LLM: "盘前报告模型暂不可用",
    PREMARKET_SECTOR_LLM: "赛道摘要模型暂不可用",
    PREMARKET_NODE: "盘前报告节点暂不可用",
    FUND_FLOW_SOURCE: "资金流数据源暂时不可用",
    FUND_FLOW_COVERAGE: "资金流覆盖不完整",
}
_REFERENCE_RE = re.compile(r"TASK-ERR-[A-F0-9]{32}")
_FUND_FLOW_ERROR_PROVIDERS = frozenset({"trade_calendar", "coverage", "tushare", "eastmoney"})
_PREMARKET_STAGES = frozenset(
    {
        "calendar",
        "parse",
        "llm",
        "followup_llm",
        "node",
        "digest_llm",  # Legacy persisted stage emitted before the current sector workflow.
        "unknown",
    }
)
_PROVENANCE = object()

TRADE_JOURNAL_NOT_FOUND = "交易日志文件不存在，请重新上传。"
TRADE_JOURNAL_INVALID_REQUEST = "交易日志请求参数无效。"

_TRADE_JOURNAL_VALUE_ERROR_MESSAGES = {
    "multipart/form-data is not supported": "仅支持 application/json 上传交易日志。",
    "request body must be an object": "请求体必须是 JSON 对象。",
    "invalid base64 upload": "上传文件编码无效。",
    "unsupported file extension": "仅支持 CSV 或 Excel 文件。",
    "uploaded file is empty": "上传文件为空。",
    "no valid trade journal rows parsed": "上传的交易日志没有可用记录。",
    "no trade journal rows after filter": "没有交易记录符合筛选条件。",
    "user_id is required": "缺少用户上下文。",
    "file_path is required": "请上传交易日志文件。",
    "account_id is required when persist_reviews is true": "保存复盘时必须指定账户。",
    "unsupported analysis_type": "不支持该分析类型。",
    "file_path must point to the authenticated user's trade journal upload directory": (
        "交易日志文件不在允许的用户目录中。"
    ),
}


def new_public_error_reference() -> str:
    """Return a non-guessable, presentation-safe correlation reference."""

    return f"TASK-ERR-{secrets.token_hex(16).upper()}"


class _TrustedPublicError(str):
    """Process-local carrier created only by :func:`capture_public_exception`."""

    def __new__(
        cls,
        *,
        category: str,
        reference: str,
        provenance: object,
    ) -> _TrustedPublicError:
        if provenance is not _PROVENANCE:
            raise TypeError("trusted public errors can only be created by the capture boundary")
        if category not in _CATEGORY_MESSAGES or _REFERENCE_RE.fullmatch(reference) is None:
            raise ValueError("invalid trusted public error")
        value = f"{_CATEGORY_MESSAGES[category]} Reference: {reference}"
        instance = super().__new__(cls, value)
        instance._public_error_category = category
        instance._public_error_reference = reference
        instance._public_error_provenance = provenance
        return instance


def public_error_message(category: str) -> str:
    """Return the fixed public message for a category without provenance."""

    return _CATEGORY_MESSAGES[category]


def _new_trusted_public_error(*, category: str, reference: str) -> _TrustedPublicError:
    return _TrustedPublicError(
        category=category,
        reference=reference,
        provenance=_PROVENANCE,
    )


def capture_public_exception(
    logger: logging.Logger,
    exception: BaseException,
    *,
    category: str,
    context: str,
) -> str:
    """Log the active exception with a fresh reference and return its safe projection.

    ``exception`` is deliberately used only for its type.  Its text and arbitrary
    attributes never participate in the public reference or message.
    """

    reference = new_public_error_reference()
    logger.exception(
        "non-task exception category=%s context=%s reference=%s exception_type=%s",
        category,
        context,
        reference,
        type(exception).__name__,
    )
    return _new_trusted_public_error(category=category, reference=reference)


def project_public_error(value: Any, *, category: str) -> str:
    """Preserve references only on an intact, same-category process-local carrier."""

    if (
        isinstance(value, _TrustedPublicError)
        and getattr(value, "_public_error_provenance", None) is _PROVENANCE
        and getattr(value, "_public_error_category", None) == category
        and _REFERENCE_RE.fullmatch(getattr(value, "_public_error_reference", "")) is not None
        and value
        == f"{_CATEGORY_MESSAGES[category]} Reference: {value._public_error_reference}"
    ):
        return value
    return public_error_message(category)


def project_premarket_degrade_reasons(reasons: Any) -> list[dict[str, Any]]:
    """Return a non-mutating safe projection of persisted premarket reasons."""

    if not isinstance(reasons, list):
        return []
    projected: list[dict[str, Any]] = []
    for item in reasons:
        if not isinstance(item, dict):
            continue
        raw_stage = item.get("stage")
        normalized_stage = str(raw_stage) if isinstance(raw_stage, str) else ""
        stage = normalized_stage if normalized_stage in _PREMARKET_STAGES else "unknown"
        if stage == "calendar":
            reason = "交易日历暂不可用"
        elif stage == "parse":
            reason = "盘前报告模型输出暂不可用"
        elif stage in {"llm", "followup_llm", "digest_llm"}:
            reason = project_public_error(item.get("reason"), category=PREMARKET_SECTOR_LLM)
        else:
            reason = project_public_error(item.get("reason"), category=PREMARKET_NODE)
        projected.append({"stage": stage, "reason": reason})
    return projected


def project_fund_flow_errors(errors: Any) -> list[dict[str, Any]]:
    """Return a non-mutating safe projection of historical fund-flow errors."""

    if not isinstance(errors, list):
        return []
    projected: list[dict[str, Any]] = []
    for item in errors:
        if not isinstance(item, dict):
            continue
        raw_provider = str(item.get("provider") or "")
        provider = raw_provider if raw_provider in _FUND_FLOW_ERROR_PROVIDERS else "unknown"
        category = FUND_FLOW_COVERAGE if provider in {"coverage", "trade_calendar"} else FUND_FLOW_SOURCE
        projected.append(
            {
                "provider": provider,
                "error": project_public_error(item.get("error"), category=category),
            }
        )
    return projected


def project_trade_journal_value_error(exception: ValueError) -> str:
    """Allow only explicit trade-journal input categories into an HTTP 400."""

    raw = str(exception)
    for prefix, message in _TRADE_JOURNAL_VALUE_ERROR_MESSAGES.items():
        if raw.startswith(prefix):
            return message
    return TRADE_JOURNAL_INVALID_REQUEST
