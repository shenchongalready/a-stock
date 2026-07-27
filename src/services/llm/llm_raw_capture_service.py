"""O-C RAWCAP(观测性维·2026-07-14):承重 LLM 原文取证——捕获入口 + worker 落库 + health 信号。

- 捕获入口在 llm_service.chat OK 路(咽喉后·llm_call_id/hashes/raw 全可达);
  ★热路径零同步写:只做门控判断 + Dramatiq actor 入队,DB 写在 worker 侧。
- 钉①失败可见:入队任何异常 → log + 进程内计数(不上抛·LLM 照常返回);
  system_health `llm_raw_capture` 信号按数据态判 WARN(启用且近 24h 承重调用 >0 但
  captures==0),防「表建了没人写」的取证层假能力。
"""

from __future__ import annotations

import json
import logging
from typing import Any

from src.config import llm_raw_capture_config as cfg
from src.infrastructure.postgres import execute, fetch_one

logger = logging.getLogger(__name__)

# 钉①:入队失败进程内计数(best-effort 可见面;跨进程聚合走 system_health 数据态信号)
_enqueue_failures = 0


def enqueue_failure_count() -> int:
    return _enqueue_failures


def should_capture(task_type: str | None) -> bool:
    return bool(cfg.LLM_RAW_CAPTURE_ENABLED) and str(task_type or "") in cfg.LLM_RAW_CAPTURE_TASK_TYPES


def maybe_capture_llm_raw(
    *,
    llm_call_id: Any,
    task_type: str | None,
    model: str | None,
    feature: str | None,
    user_id: Any,
    prompt_hash: str | None,
    response_hash: str | None,
    raw_request: dict[str, Any],
    raw_response: Any,
) -> bool:
    """chat OK 路捕获入口:门控 → actor 入队(零同步写);失败 log+计数、恒不上抛。"""
    global _enqueue_failures
    if not should_capture(task_type):
        return False
    try:
        from src.infrastructure.task_queue import configure_dramatiq_broker

        configure_dramatiq_broker()
        from src.workers.tasks import capture_llm_raw

        capture_llm_raw.send(
            {
                "llm_call_id": int(llm_call_id) if llm_call_id is not None else None,
                "task_type": str(task_type or ""),
                "model": model,
                "feature": feature,
                "user_id": int(user_id) if user_id is not None else None,
                "prompt_hash": str(prompt_hash or ""),
                "response_hash": response_hash,
                "raw_request": raw_request,
                "raw_response": raw_response if isinstance(raw_response, str) else json.dumps(raw_response, ensure_ascii=False, default=str),
            }
        )
        return True
    except Exception:  # noqa: BLE001 - 钉①:取证是旁路,任何失败不阻断 LLM 主链路
        _enqueue_failures += 1
        logger.warning(
            "llm raw capture enqueue failed task_type=%s llm_call_id=%s failures=%s",
            task_type,
            llm_call_id,
            _enqueue_failures,
            exc_info=True,
        )
        return False


def insert_llm_raw_capture(payload: dict[str, Any]) -> None:
    """worker 侧落库(actor 体调用·同步写在 worker 不在热路径)。"""
    execute(
        """
        INSERT INTO llm_raw_captures (
            llm_call_id, task_type, model, feature, user_id,
            prompt_hash, response_hash, raw_request, raw_response
        )
        VALUES (
            :llm_call_id, :task_type, :model, :feature, :user_id,
            :prompt_hash, :response_hash, CAST(:raw_request AS jsonb), :raw_response
        )
        """,
        {
            "llm_call_id": payload.get("llm_call_id"),
            "task_type": str(payload.get("task_type") or ""),
            "model": payload.get("model"),
            "feature": payload.get("feature"),
            "user_id": payload.get("user_id"),
            "prompt_hash": str(payload.get("prompt_hash") or ""),
            "response_hash": payload.get("response_hash"),
            "raw_request": json.dumps(payload.get("raw_request") or {}, ensure_ascii=False, default=str),
            "raw_response": payload.get("raw_response"),
        },
    )


def purge_expired_captures(*, retention_days: int | None = None) -> int:
    """滚动保留:删 captured_at 过期行(日 job 调用);返回删除行数。"""
    days = int(retention_days if retention_days is not None else cfg.LLM_RAW_CAPTURE_RETENTION_DAYS)
    row = fetch_one(
        """
        WITH deleted AS (
            DELETE FROM llm_raw_captures
            WHERE captured_at < now() - make_interval(days => :days)
            RETURNING 1
        )
        SELECT COUNT(*) AS deleted_count FROM deleted
        """,
        {"days": max(1, days)},
    )
    return int((row or {}).get("deleted_count") or 0)


def raw_capture_health_signal(counts: dict[str, Any] | None = None) -> dict[str, Any]:
    """system_health `llm_raw_capture` 信号(数据态·钉①):启用且近 24h 承重 OK 调用 >0
    但 captures==0 → WARN(取证层假能力);未启用 → OK+DISABLED 态(诚实标·不装受控)。
    ⑥收尾(a2):counts 注入(dashboard 已随 llm 打包带出 weighted_calls/captures)→ 零查;
    None(独立调用/注入缺)→ 原径自查(判定逻辑单一份·两径同门)。"""
    if not cfg.LLM_RAW_CAPTURE_ENABLED:
        return {"status": "OK", "state": "DISABLED", "note": "raw capture 总闸关闭·取证不可用(显式配置态)"}
    if counts is None:
        task_types = sorted(cfg.LLM_RAW_CAPTURE_TASK_TYPES)
        counts = fetch_one(
            """
            SELECT
                (SELECT COUNT(*) FROM llm_calls
                 WHERE task_type = ANY(:task_types) AND status = 'OK'
                   AND created_at >= now() - INTERVAL '24 hours') AS weighted_calls,
                (SELECT COUNT(*) FROM llm_raw_captures
                 WHERE captured_at >= now() - INTERVAL '24 hours') AS captures
            """,
            {"task_types": task_types},
        ) or {}
    weighted_calls = int(counts.get("weighted_calls") or 0)
    captures = int(counts.get("captures") or 0)
    if weighted_calls > 0 and captures == 0:
        return {
            "status": "WARN",
            "state": "ENABLED_NOT_CAPTURING",
            "weighted_calls_24h": weighted_calls,
            "captures_24h": captures,
            "note": "近 24h 有承重 LLM 调用但零捕获——取证链疑断(worker/broker/表)",
        }
    return {
        "status": "OK",
        "state": "ENABLED",
        "weighted_calls_24h": weighted_calls,
        "captures_24h": captures,
    }
