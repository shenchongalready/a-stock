from __future__ import annotations

import hashlib
import json
import logging
import threading
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Mapping
from zoneinfo import ZoneInfo


logger = logging.getLogger(__name__)

QUEUE_INTERACTIVE = "interactive"
QUEUE_ALERT = "alert"
QUEUE_INGEST = "ingest"
QUEUE_LLM = "llm"
QUEUE_BACKFILL = "backfill"
QUEUE_DEFAULT = "default"

TASK_QUEUE_NAMES = (
    QUEUE_INTERACTIVE,
    QUEUE_ALERT,
    QUEUE_INGEST,
    QUEUE_LLM,
    QUEUE_BACKFILL,
    QUEUE_DEFAULT,
)

QUEUE_STATEMENT_TIMEOUT_MS = {
    QUEUE_ALERT: 10_000,
    QUEUE_INTERACTIVE: 30_000,
    QUEUE_LLM: 30_000,
    QUEUE_INGEST: 120_000,
    QUEUE_BACKFILL: 300_000,
    QUEUE_DEFAULT: 30_000,
}


@dataclass(frozen=True)
class ConcurrencyKeyContext:
    task_type: str
    payload: Mapping[str, Any]
    created_by_user_id: int | None
    account_id: int | None
    idempotency_key: str | None


ConcurrencyKeyBuilder = Callable[[ConcurrencyKeyContext], str | None]


@dataclass(frozen=True)
class TaskExecutionPolicy:
    queue_name: str
    statement_timeout_ms: int
    concurrency_key_builder: ConcurrencyKeyBuilder | None = None

    def concurrency_key(self, context: ConcurrencyKeyContext) -> str | None:
        if self.concurrency_key_builder is None:
            return None
        return self.concurrency_key_builder(context)


def _policy(queue_name: str, builder: ConcurrencyKeyBuilder | None = None) -> TaskExecutionPolicy:
    return TaskExecutionPolicy(
        queue_name=queue_name,
        statement_timeout_ms=QUEUE_STATEMENT_TIMEOUT_MS[queue_name],
        concurrency_key_builder=builder,
    )


def _scope(context: ConcurrencyKeyContext) -> dict[str, Any]:
    payload = context.payload
    return {
        "user_id": context.created_by_user_id if context.created_by_user_id is not None else payload.get("user_id"),
        "account_id": context.account_id if context.account_id is not None else payload.get("account_id"),
        "family_id": payload.get("family_id"),
    }


def _key(task_type: str, resource: Mapping[str, Any]) -> str:
    encoded = json.dumps(resource, ensure_ascii=True, sort_keys=True, separators=(",", ":"), default=str)
    digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:32]
    return f"{task_type}:{digest}"


def _news_incremental_key(context: ConcurrencyKeyContext) -> str:
    return _key(context.task_type, {"scope": _scope(context)})


def _event_news_key(context: ConcurrencyKeyContext) -> str:
    return _key(context.task_type, {"scope": _scope(context)})


def _market_incremental_key(context: ConcurrencyKeyContext) -> str:
    return _key(context.task_type, {"scope": "global"})


def _target_date(context: ConcurrencyKeyContext) -> str:
    payload = context.payload
    direct = payload.get("target_trade_date") or payload.get("trade_date") or payload.get("end_date")
    if direct:
        return str(direct)[:10]
    factor_payload = payload.get("factor_snapshot")
    if isinstance(factor_payload, Mapping):
        nested = factor_payload.get("end_date") or factor_payload.get("start_date")
        if nested:
            return str(nested)[:10]
    if context.idempotency_key:
        import re

        matched = re.search(r"\d{4}-\d{2}-\d{2}", context.idempotency_key)
        if matched:
            return matched.group(0)
    return datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()


def _global_pipeline_key(context: ConcurrencyKeyContext) -> str:
    return _key(context.task_type, {"target_date": _target_date(context)})


def _single_stock_key(context: ConcurrencyKeyContext) -> str | None:
    ts_code = str(context.payload.get("ts_code") or "").strip().upper()
    if not ts_code:
        return None
    return _key(context.task_type, {"scope": _scope(context), "ts_code": ts_code})


def _attribution_snapshot_key(context: ConcurrencyKeyContext) -> str | None:
    payload = context.payload
    required = (
        "user_id",
        "account_id",
        "canonical_start_date",
        "canonical_end_date",
        "benchmark_index_code",
        "methodology_version",
        "input_version",
    )
    if any(payload.get(field) in (None, "") for field in required):
        return None
    return _key(
        context.task_type,
        {field: payload.get(field) for field in required},
    )


_INTERACTIVE_TASKS = {
    "factor.snapshot_refresh",
    "market.holding_sync",
    "portfolio.risk_snapshot",
    "portfolio.attribution_snapshot",
    "report.input_snapshot",
    "report.stock_analysis",
    "shadow_account.analyze",
    "trade_journal.analyze",
}
_ALERT_TASKS = {"alert.evaluation", "event.market_signal_sync"}
_INGEST_TASKS = {
    "events.narrative_grouping",
    "macro.polymarket_sync",
    "market.incremental_sync",
    "news.event_ingest",
    "news.incremental_sync",
    "news.targeted_fetch",
    "report.event_driven",
}
_LLM_TASKS = {
    "news.entity_disambiguation",
    "news.investor_qa_sync",
    "news.theme_tagging",
    "report.premarket",
}
_BACKFILL_TASKS = {
    "alert.watch_conditions_backfill",
    "announcement.full_upgrade",
    "announcement.insights_backfill",
    "data.catchup_once",
    "data.coverage_snapshot",
    "data.coverage_summary_refresh",
    "data.historical_backfill_once",
    "event.extraction_backfill",
    "event.market_signal_backfill",
    "event.postmarket_pipeline",
    "event.study_snapshot",
    "event.validation_backfill",
    "factor.history_backfill",
    "factor.direction_monitor",
    "factor.snapshot_backfill",
    "factor.validation_refresh",
    "factor_science.periodic_research",
    "fundamental.gap_backfill",
    "fundamental.incremental_sync",
    "market.adj_factor_backfill",
    "market.backfill",
    "market.concept_attribution_sync",
    "market.daily_returns_refresh",
    "market.regime_snapshot",
    "market.repair",
    "market.research_snapshot_pipeline",
    "market.signal_backfill",
    "news.postprocess_backfill",
    "news.provider_backfill",
    "quant.backtest_run",
    "quant.factor_bench",
    "research.derived_freshness",
    "research.pdf_analysis",
    "risk_model.bulk_backfill",
    "risk_model.daily_backfill",
}
_DEFAULT_TASKS = {"infra.smoke", "provider.health_snapshot"}


TASK_EXECUTION_POLICY: dict[str, TaskExecutionPolicy] = {
    **{task_type: _policy(QUEUE_INTERACTIVE) for task_type in _INTERACTIVE_TASKS},
    **{task_type: _policy(QUEUE_ALERT) for task_type in _ALERT_TASKS},
    **{task_type: _policy(QUEUE_INGEST) for task_type in _INGEST_TASKS},
    **{task_type: _policy(QUEUE_LLM) for task_type in _LLM_TASKS},
    **{task_type: _policy(QUEUE_BACKFILL) for task_type in _BACKFILL_TASKS},
    **{task_type: _policy(QUEUE_DEFAULT) for task_type in _DEFAULT_TASKS},
}

TASK_EXECUTION_POLICY["news.incremental_sync"] = _policy(QUEUE_INGEST, _news_incremental_key)
TASK_EXECUTION_POLICY["news.event_ingest"] = _policy(QUEUE_INGEST, _event_news_key)
TASK_EXECUTION_POLICY["report.event_driven"] = _policy(QUEUE_INGEST, _event_news_key)
TASK_EXECUTION_POLICY["market.incremental_sync"] = _policy(QUEUE_INGEST, _market_incremental_key)
# BE-017(2026-07-16):coverage 刷新走 concurrency_key(仅 queued/running 单飞·终态放行新任务)
# ——替 route 层固定永久 idempotency_key(首次 succeeded 后永远复用旧终态=刷新永久失效根因)。
# 键形复用 _market_incremental_key(global scope 单飞·task_type 进键自然区分)。
TASK_EXECUTION_POLICY["data.coverage_snapshot"] = _policy(QUEUE_BACKFILL, _market_incremental_key)
TASK_EXECUTION_POLICY["market.research_snapshot_pipeline"] = _policy(QUEUE_BACKFILL, _global_pipeline_key)
TASK_EXECUTION_POLICY["event.postmarket_pipeline"] = _policy(QUEUE_BACKFILL, _global_pipeline_key)
TASK_EXECUTION_POLICY["factor.snapshot_refresh"] = _policy(QUEUE_INTERACTIVE, _single_stock_key)
TASK_EXECUTION_POLICY["report.stock_analysis"] = _policy(QUEUE_INTERACTIVE, _single_stock_key)
TASK_EXECUTION_POLICY["portfolio.attribution_snapshot"] = _policy(
    QUEUE_INTERACTIVE,
    _attribution_snapshot_key,
)

DEFAULT_TASK_EXECUTION_POLICY = _policy(QUEUE_DEFAULT)
_WARNED_UNKNOWN_TASK_TYPES: set[str] = set()
_WARN_LOCK = threading.Lock()


def get_task_execution_policy(task_type: str) -> TaskExecutionPolicy:
    normalized = str(task_type or "").strip()
    policy = TASK_EXECUTION_POLICY.get(normalized)
    if policy is not None:
        return policy
    with _WARN_LOCK:
        first_warning = normalized not in _WARNED_UNKNOWN_TASK_TYPES
        _WARNED_UNKNOWN_TASK_TYPES.add(normalized)
    if first_warning:
        logger.warning("unregistered task execution policy; falling back to default task_type=%s", normalized or "<empty>")
    return DEFAULT_TASK_EXECUTION_POLICY


__all__ = [
    "ConcurrencyKeyContext",
    "DEFAULT_TASK_EXECUTION_POLICY",
    "QUEUE_ALERT",
    "QUEUE_BACKFILL",
    "QUEUE_DEFAULT",
    "QUEUE_INGEST",
    "QUEUE_INTERACTIVE",
    "QUEUE_LLM",
    "TASK_EXECUTION_POLICY",
    "TASK_QUEUE_NAMES",
    "TaskExecutionPolicy",
    "get_task_execution_policy",
]
