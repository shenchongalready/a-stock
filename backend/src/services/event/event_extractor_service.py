from __future__ import annotations

import json
import logging
import re
import uuid
import hashlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

from src.config import scoring_constants as scoring
from src.infrastructure.task_execution_context import TaskExecutionHalt
from src.services.event.hint_topic_map import hint_topics_for
from src.services.ops.ashare_mapper_service import detect_topics, get_mapping_snapshot, serialize_topics
from src.services.shared.confidence_engine import (
    compute_event_confidence,
    source_confidence as default_source_confidence,
    source_priority,
    source_tier,
)
from src.services.event_query_service import (
    existing_event_for_news_pg,
    insert_event_entity_pg,
    list_news_for_event_extraction_by_postgres_ids,
    list_news_for_event_extraction,
    list_news_for_event_extraction_by_legacy_ids,
    list_unextracted_event_news_candidates,
    upsert_extracted_event_pg,
)
from src.services.data_sync.data_sync_unit_service import (
    mark_unit_failed,
    mark_units_ok_bulk,
    prepare_sync_units,
    release_running_units,
    unit_status_counts,
)
from src.services.data_sync.unit_runner import run_unit_replan_loop

logger = logging.getLogger(__name__)


EVENT_TYPE_KEYWORDS: list[tuple[str, list[str]]] = [
    ("earnings", ["财报", "业绩", "营收", "利润", "guidance", "earnings"]),
    ("product_launch", ["发布", "launch", "新产品", "平台", "芯片"]),
    ("policy", ["政策", "监管", "制裁", "关税", "禁令", "法案"]),
    ("supply_chain", ["供应", "产能", "扩产", "短缺", "订单", "capex"]),
    ("price_move", ["涨价", "价格", "铜价", "油价", "运价", "期货"]),
    ("geopolitics", ["战争", "冲突", "NATO", "地缘", "袭击"]),
]

POLARITY_POSITIVE = ["利好", "增长", "扩产", "上调", "突破", "大涨", "中标", "复苏"]
POLARITY_NEGATIVE = ["利空", "下跌", "制裁", "亏损", "短缺", "下调", "风险", "冲突"]


@dataclass(frozen=True)
class _ExtractionOutcome:
    news_id: int
    created: int
    skipped: int
    event_ids: list[str]
    reason: str | None = None


def _guess_event_type(text: str) -> str:
    lower = text.lower()
    for event_type, words in EVENT_TYPE_KEYWORDS:
        if any(w.lower() in lower for w in words):
            return event_type
    return "other"


def _guess_polarity(text: str) -> str:
    pos = sum(w in text for w in POLARITY_POSITIVE)
    neg = sum(w in text for w in POLARITY_NEGATIVE)
    if pos and neg:
        return "mixed"
    if pos:
        return "positive"
    if neg:
        return "negative"
    return "unknown"


def _event_level(impact_level: str | None) -> str:
    return {
        "CRITICAL": "L1",
        "HIGH": "L2",
        "MEDIUM": "L2",
        "LOW": "L3",
    }.get((impact_level or "").upper(), "L3")


def _extraction_confidence(news: dict[str, Any], *, direct_ts_codes: bool) -> float:
    source = news.get("source")
    if direct_ts_codes:
        return scoring.EVENT_EXTRACTOR_DIRECT_CONFIDENCE.get(
            str(source or ""),
            scoring.EVENT_EXTRACTOR_DIRECT_DEFAULT_CONFIDENCE,
        )
    return scoring.EVENT_EXTRACTOR_INDIRECT_CONFIDENCE.get(
        str(source or ""),
        scoring.EVENT_EXTRACTOR_INDIRECT_DEFAULT_CONFIDENCE,
    )


def _entity_slug(name: str) -> str:
    value = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff]+", "_", name).strip("_").lower()
    return value or uuid.uuid4().hex


def _entity_id_for_topic(name: str) -> str:
    return f"slug:{_entity_slug(name)}"


def _split_ts_codes(value: object) -> list[str]:
    if not value:
        return []
    return [
        item.strip().upper()
        for item in str(value).split(",")
        if item and item.strip()
    ]


def extract_events_from_recent_news(
    *,
    limit: int = 50,
    sources: list[str] | None = None,
    checkpoint: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    try:
        mapping = get_mapping_snapshot(include_proposed=True)  # C-0f ① 打标档:PROPOSED 进影子验证链
    except Exception as exc:  # noqa: BLE001 - DE-FAB(T3)：mapping 加载失败显式降级、不崩不静默
        return _mapping_load_degrade(exc)
    news_rows = list_news_for_event_extraction(limit=limit, sources=sources)
    return _extract_events_from_rows(news_rows, mapping, checkpoint=checkpoint)


def extract_events_for_news_ids(news_ids: list[int]) -> dict[str, Any]:
    if not news_ids:
        return {"created": 0, "skipped": 0, "event_ids": [], "degraded": False, "degrade_reasons": []}
    try:
        mapping = get_mapping_snapshot(include_proposed=True)  # C-0f ① 打标档
    except Exception as exc:  # noqa: BLE001 - DE-FAB(T3)：mapping 加载失败显式降级
        return _mapping_load_degrade(exc)
    news_rows = list_news_for_event_extraction_by_legacy_ids(news_ids)
    return _extract_events_from_rows(news_rows, mapping)


def _mapping_load_degrade(exc: Exception) -> dict[str, Any]:
    return {
        "created": 0, "skipped": 0, "event_ids": [], "degraded": True,
        "degrade_reasons": [{"stage": "mapping_snapshot", "count": 1, "sample": str(exc)[:200]}],
    }


def _extract_events_from_rows(
    news_rows: list[dict[str, Any]],
    mapping: dict[str, Any],
    *,
    checkpoint: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    created = 0
    skipped = 0
    event_ids: list[str] = []
    degrade_reasons: list[dict[str, Any]] = []
    for news in news_rows:
        if checkpoint is not None:
            checkpoint("event_workflow.extraction.before_row_persist")
        try:
            # H3-3:hint 补召回降级经 degrade_sink 上浮(同一 list·degraded 布尔自动覆盖)
            if checkpoint is None:
                outcome = _extract_event_from_row(
                    news, mapping, check_existing=True, degrade_sink=degrade_reasons
                )
            else:
                outcome = _extract_event_from_row(
                    news,
                    mapping,
                    check_existing=True,
                    degrade_sink=degrade_reasons,
                    checkpoint=checkpoint,
                )
        except TaskExecutionHalt:
            raise
        except Exception as exc:  # noqa: BLE001 - DE-FAB(T3)：单条抽取失败显式记降级、不崩不静默(created/skipped 不动)
            degrade_reasons.append(
                {"stage": "extract_row", "news_id": news.get("postgres_news_id") or news.get("id"), "error": str(exc)[:200]}
            )
            continue
        created += outcome.created
        skipped += outcome.skipped
        event_ids.extend(outcome.event_ids)
    return {
        "created": created, "skipped": skipped, "event_ids": event_ids,
        "degraded": bool(degrade_reasons), "degrade_reasons": degrade_reasons,
    }


def backfill_event_extraction_history(
    *,
    sources: list[str] | None = None,
    start_date: Any | None = None,
    end_date: Any | None = None,
    limit: int = 5000,
    batch_size: int = 500,
    workers: int | None = None,
    run_until_empty: bool = True,
    max_rounds: int = 200,
    task_run_id: int | None = None,
    progress_callback: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    worker_count = max(1, min(int(workers or 8), 16))
    round_limit = max(100, min(int(limit), 50_000))
    claim_limit = max(worker_count, min(max(int(batch_size), worker_count * 4), 5_000))
    group_key = _event_extraction_group_key(sources=sources, start_date=start_date, end_date=end_date)
    mapping = get_mapping_snapshot(include_proposed=True)  # C-0f ① 打标档
    # Thin shell over run_unit_replan_loop (CONSOLIDATE-001 P3f-2). Like announcement it is a
    # replan outer round + claim-drain, but reclaim="initial" (once, up front), and its cancel
    # releases the just-claimed batch back to PENDING before stopping (release_claimed opts into
    # that mid-claim check). plan_round always returns has_rows=True so the final empty fetch still
    # counts as a round (event's `while rounds < max_rounds` shape); should_continue stops on no
    # candidates. 性能铁律: round count, claim limit, the initial reclaim, the candidates-empty
    # termination, and the mid-claim release are transcribed verbatim.
    total_created = 0
    total_skipped = 0
    total_failed = 0
    total_checked = 0
    total_planned = 0
    total_inserted = 0
    after_news_id: int | None = None
    sample_event_ids: list[str] = []
    round_candidates = 0
    round_no = 0
    max_rounds_eff = max(int(max_rounds), 1)

    def plan_round() -> dict[str, Any]:
        nonlocal after_news_id, total_planned, total_inserted, round_candidates, round_no
        round_no += 1
        candidates = list_unextracted_event_news_candidates(
            limit=round_limit,
            sources=sources,
            start_date=start_date,
            end_date=end_date,
            after_news_id=after_news_id,
            exclude_group_key=None,
        )
        round_candidates = len(candidates)
        if candidates:
            after_news_id = max(int(row["postgres_news_id"]) for row in candidates if row.get("postgres_news_id") is not None)
        units = [
            {
                "dataset": "event_extraction",
                "provider": str(row.get("source") or "news"),
                "entity_type": "news_article",
                "entity_id": str(row["postgres_news_id"]),
                "window_start": _date_only(row.get("published_at") or row.get("created_at")),
                "window_end": _date_only(row.get("published_at") or row.get("created_at")),
                "max_attempts": 3,
                "idempotency_key": f"{group_key}:{row['postgres_news_id']}",
                "metadata": {
                    "postgres_news_id": int(row["postgres_news_id"]),
                    "legacy_news_id": row.get("legacy_news_id"),
                    "source": row.get("source"),
                    "published_at": str(row.get("published_at") or ""),
                },
            }
            for row in candidates
        ]
        prepared = prepare_sync_units(group_key=group_key, units=units, task_run_id=task_run_id)
        total_planned += int(prepared.get("planned") or 0)
        total_inserted += int(prepared.get("inserted") or 0)
        return {"has_rows": True, "has_candidates": bool(candidates), "inserted": int(prepared.get("inserted") or 0)}

    def on_round_prepared() -> None:
        if progress_callback:
            progress_callback(total_checked, max(total_checked + round_candidates, 1), f"event extraction planning round {round_no}")

    def process_batch(claimed: list[dict[str, Any]]) -> list[dict[str, Any]]:
        nonlocal total_checked, total_created, total_skipped, total_failed
        batch = _process_event_extraction_units(claimed, mapping, worker_count=worker_count)
        total_checked += int(batch["checked"])
        total_created += int(batch["created"])
        total_skipped += int(batch["skipped"])
        total_failed += int(batch["failed"])
        sample_event_ids.extend(str(event_id) for event_id in batch["event_ids"][: max(0, 1000 - len(sample_event_ids))])
        if progress_callback:
            progress_callback(total_checked, max(total_checked + round_candidates, total_checked, 1), "event extraction running")
        return []

    def release_claimed(claimed: list[dict[str, Any]]) -> None:
        release_running_units([int(unit["id"]) for unit in claimed], reason="cancelled before event extraction batch")

    outcome = run_unit_replan_loop(
        group_key=group_key,
        plan_round=plan_round,
        process_batch=process_batch,
        claim_limit=claim_limit,
        max_rounds=max_rounds_eff,
        run_until_empty=run_until_empty,
        reclaim="initial",
        reclaim_stale_minutes=30,
        cancel_check=cancel_check,
        on_round_prepared=on_round_prepared,
        should_continue=lambda plan, claimed_this_round: bool(plan.get("has_candidates")) and run_until_empty,
        release_claimed=release_claimed,
        task_run_id=task_run_id,
    )

    return _event_extraction_result(
        group_key=group_key,
        rounds=outcome.rounds,
        checked=total_checked,
        created=total_created,
        skipped=total_skipped,
        failed=total_failed,
        planned=total_planned,
        inserted=total_inserted,
        event_ids=sample_event_ids,
        cancelled=outcome.cancelled,
        stop_reason="cancelled" if outcome.cancelled else ("max_rounds" if outcome.rounds >= max_rounds_eff else "empty"),
    )


def _process_event_extraction_units(
    units: list[dict[str, Any]],
    mapping: dict[str, Any],
    *,
    worker_count: int,
) -> dict[str, Any]:
    unit_by_news_id = {
        int((unit.get("metadata") or {}).get("postgres_news_id") or unit.get("entity_id")): unit
        for unit in units
    }
    news_rows = list_news_for_event_extraction_by_postgres_ids(list(unit_by_news_id))
    news_by_id = {int(row["postgres_news_id"]): row for row in news_rows if row.get("postgres_news_id") is not None}
    ok_unit_ids: list[int] = []
    metadata_by_unit_id: dict[int, dict[str, Any]] = {}
    failed = 0
    created = 0
    skipped = 0
    event_ids: list[str] = []

    missing_news_ids = sorted(set(unit_by_news_id) - set(news_by_id))
    for news_id in missing_news_ids:
        unit = unit_by_news_id[news_id]
        mark_unit_failed(int(unit["id"]), error_code="NEWS_NOT_FOUND", error_summary=f"news article {news_id} not found")
        failed += 1

    with ThreadPoolExecutor(max_workers=max(1, worker_count)) as executor:
        futures = {
            executor.submit(_extract_event_from_row, news, mapping, False): int(news_id)
            for news_id, news in news_by_id.items()
        }
        for future in as_completed(futures):
            news_id = futures[future]
            unit = unit_by_news_id[news_id]
            try:
                outcome = future.result()
            except Exception as exc:  # noqa: BLE001
                mark_unit_failed(
                    int(unit["id"]),
                    error_code=exc.__class__.__name__,
                    error_summary=str(exc),
                    metadata={"postgres_news_id": news_id},
                )
                failed += 1
                continue
            created += outcome.created
            skipped += outcome.skipped
            event_ids.extend(outcome.event_ids)
            ok_unit_ids.append(int(unit["id"]))
            metadata_by_unit_id[int(unit["id"])] = {
                "postgres_news_id": news_id,
                "created": outcome.created,
                "skipped": outcome.skipped,
                "event_ids": outcome.event_ids[:10],
                "reason": outcome.reason,
            }
    mark_units_ok_bulk(ok_unit_ids, rows_fetched=1, rows_written=1, metadata_by_unit_id=metadata_by_unit_id)
    return {
        "checked": len(units),
        "created": created,
        "skipped": skipped,
        "failed": failed,
        "event_ids": event_ids,
    }


def _hint_only_topics(
    news: dict[str, Any],
    *,
    text_topics: list[str],
    degrade_sink: list[dict[str, Any]] | None = None,
) -> list[str]:
    """C-3 hint 补召回:RSS 赛道 hint → 校准表 → **ACTIVE** topic 交集,去掉正文已命中的。

    消费纪律:hint 只对 ACTIVE topic 生效(PROPOSED 走影子链、不经 hint 进链)——
    打标档 mapping(include_proposed=True)只用于正文命中,这里独立取 ACTIVE 快照。
    补召回失败(map/快照异常)显式降级、不毁正文链(召回缺失≠数据造假);
    H3-3(观测性维·2026-07-14):降级并入 degrade_sink(非仅 log·随链上浮到报告降级面)。
    """
    sector_hint = str(news.get("sector_hint") or "") or None
    if not sector_hint:
        return []
    try:
        active_topics = set(get_mapping_snapshot(include_proposed=False))
        mapped = hint_topics_for(sector_hint, active_topics)
    except Exception as exc:  # noqa: BLE001 - DE-FAB:hint 补召回失败不毁正文抽取,显式留痕
        logger.warning(
            "hint recall degraded news_id=%s sector_hint=%s", news.get("postgres_news_id") or news.get("id"), sector_hint,
            exc_info=True,
        )
        if degrade_sink is not None:
            degrade_sink.append(
                {
                    "stage": "hint_recall",
                    "news_id": news.get("postgres_news_id") or news.get("id"),
                    "sector_hint": sector_hint,
                    "error": str(exc)[:200],
                }
            )
        return []
    return [topic for topic in mapped if topic not in text_topics]


def _extract_event_from_row(
    news: dict[str, Any],
    mapping: dict[str, Any],
    check_existing: bool = True,
    degrade_sink: list[dict[str, Any]] | None = None,
    checkpoint: Callable[[str], None] | None = None,
    session: Any | None = None,
) -> _ExtractionOutcome:
    news_id = int(news["postgres_news_id"]) if news.get("postgres_news_id") is not None else int(news["id"])
    text = " ".join(str(news.get(k) or "") for k in ("title", "summary", "content", "related_industries"))
    topics = detect_topics(text, mapping)
    hint_only_topics = _hint_only_topics(news, text_topics=topics, degrade_sink=degrade_sink)
    topics = topics + hint_only_topics
    direct_ts_codes = _split_ts_codes(news.get("related_ts_codes"))
    if not topics and not direct_ts_codes:
        return _ExtractionOutcome(news_id=news_id, created=0, skipped=1, event_ids=[], reason="no_topics_or_stock_links")
    if check_existing:
        existing = existing_event_for_news_pg(
            legacy_news_id=int(news["id"]) if news.get("id") is not None else None,
            postgres_news_id=int(news["postgres_news_id"]) if news.get("postgres_news_id") is not None else None,
        )
        if existing:
            return _ExtractionOutcome(news_id=news_id, created=0, skipped=1, event_ids=[existing["event_id"]], reason="existing_event")
    event_id = str(uuid.uuid4())
    source = news.get("source")
    source_conf = float(news.get("source_confidence") or news.get("credibility_score") or default_source_confidence(source))
    extraction_conf = _extraction_confidence(news, direct_ts_codes=bool(direct_ts_codes))
    confidence = compute_event_confidence(
        source_confidence=source_conf,
        extraction_confidence=extraction_conf,
        mapping_confidence=(
            scoring.EVENT_EXTRACTOR_DIRECT_MAPPING_CONFIDENCE
            if direct_ts_codes
            else scoring.EVENT_EXTRACTOR_INDIRECT_MAPPING_CONFIDENCE
        ),
    )
    confidence["source"] = {
        "name": source,
        "tier": source_tier(source),
        "priority": source_priority(source),
    }
    affected_topics = serialize_topics(topics)
    affected_industries = news.get("related_industries", "").split(",") if news.get("related_industries") else []
    now = datetime.now()
    if checkpoint is not None:
        checkpoint("event_workflow.extraction.before_event_persist")
    upsert_kwargs = {
        "event": {
            "event_id": event_id,
            "event_title": news["title"],
            "event_type": _guess_event_type(text),
            "event_level": _event_level(news.get("impact_level")),
            "event_region": news.get("country") or "unknown",
            "event_time": news.get("published_at"),
            "event_summary": news.get("summary") or news.get("content"),
            "affected_industries": affected_industries,
            "affected_topics": _json_list(affected_topics),
            "polarity": _guess_polarity(text),
            "event_confidence": extraction_conf,
            "final_confidence": confidence["final_confidence"],
            "confidence_breakdown": confidence,
            # C-3 洞二:hint-only 命中(仅赛道 hint、正文未命中)记进 event metadata——
            # 下游 impacts 落库门凭此对该 topic 的成员降档(打折→weak/secondary)
            "metadata": {
                "source": "event_extractor_service",
                **(
                    {"sector_hint": str(news.get("sector_hint")), "hint_only_topics": hint_only_topics}
                    if hint_only_topics
                    else {}
                ),
            },
            "created_at": now,
        },
        "news": news,
    }
    if session is not None:
        upsert_kwargs["session"] = session
    upsert_extracted_event_pg(**upsert_kwargs)
    for topic in topics:
        if checkpoint is not None:
            checkpoint("event_workflow.extraction.before_entity_persist")
        entity_kwargs = {
            "role": "mentioned",
            "confidence": scoring.EVENT_EXTRACTOR_ENTITY_CONFIDENCE,
        }
        if session is not None:
            entity_kwargs["session"] = session
        insert_event_entity_pg(event_id, _entity_id_for_topic(topic), **entity_kwargs)
    return _ExtractionOutcome(news_id=news_id, created=1, skipped=0, event_ids=[event_id])


def _event_extraction_group_key(*, sources: list[str] | None, start_date: Any | None, end_date: Any | None) -> str:
    payload = {
        "sources": sorted(str(source) for source in (sources or []) if str(source).strip()),
        "start_date": str(start_date or ""),
        "end_date": str(end_date or ""),
    }
    digest = hashlib.sha1(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:12]
    return f"event-extraction:{digest}"


def _date_only(value: Any) -> Any | None:
    if value is None:
        return None
    if hasattr(value, "date"):
        return value.date()
    return str(value)[:10]


def _event_extraction_result(
    *,
    group_key: str,
    rounds: int,
    checked: int,
    created: int,
    skipped: int,
    failed: int,
    planned: int,
    inserted: int,
    event_ids: list[str],
    cancelled: bool,
    stop_reason: str,
) -> dict[str, Any]:
    return {
        "group_key": group_key,
        "rounds": rounds,
        "checked": checked,
        "created": created,
        "skipped": skipped,
        "failed": failed,
        "planned": planned,
        "inserted": inserted,
        "event_ids": event_ids[:1000],
        "unit_status": unit_status_counts(group_key),
        "cancelled": cancelled,
        "stop_reason": stop_reason,
    }


def _json_list(value: str) -> list[Any]:
    if not value:
        return []
    try:
        parsed = json.loads(value)
    except Exception:
        return []
    return parsed if isinstance(parsed, list) else []
