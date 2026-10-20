from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Callable

from src.config import scoring_constants as scoring
from src.services.ops.ashare_mapper_service import candidate_impacts_for_topics
from src.services.shared.confidence_engine import (
    compute_event_confidence,
    mapping_confidence_for_source,
)
from src.services.data_sync.data_quality_gate_service import assess_required_datasets
from src.services.event.event_extractor_service import extract_events_from_recent_news
from src.services.event_query_service import (
    direct_stock_targets_for_event as pg_direct_stock_targets_for_event,
    event_impact_exists as pg_event_impact_exists,
    event_source_profile as pg_event_source_profile,
    insert_event_impact as pg_insert_event_impact,
    list_events_by_ids,
    list_recent_event_impacts_for_report,
    stock_name_pg,
)
from src.services.market.market_validator_service import pending_market_validation, validate_event_impacts
from src.services.news_service import sync_news
from src.services.report.report_service import save_report
from src.services.event.signal_event_service import sync_market_signal_events
from src.workflows.event_driven_news_orchestration import run_event_driven_news_workflow_impl


def run_event_driven_news_workflow(
    *,
    sync_sources: list[str] | None = None,
    limit_per_source: int = 20,
    news_limit: int = 80,
    write_report: bool = True,
    family_id: int | None = None,
    user_id: int | None = None,
    account_id: int | None = None,
    portfolio_id: int | None = None,
    include_market_signals: bool = True,
    validate_market: bool = True,
    checkpoint: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    return run_event_driven_news_workflow_impl(
        sync_sources=sync_sources,
        limit_per_source=limit_per_source,
        news_limit=news_limit,
        write_report=write_report,
        family_id=family_id,
        user_id=user_id,
        account_id=account_id,
        portfolio_id=portfolio_id,
        include_market_signals=include_market_signals,
        validate_market=validate_market,
        checkpoint=checkpoint,
        sync_news_fn=sync_news,
        extract_events_fn=extract_events_from_recent_news,
        create_impacts_fn=create_impacts_for_events,
        sync_market_signals_fn=sync_market_signal_events,
        validate_impacts_fn=validate_event_impacts,
        save_report_fn=_save_event_report,
    )


def create_impacts_for_events(
    event_ids: list[str],
    *,
    checkpoint: Callable[[str], None] | None = None,
    session: Any | None = None,
    defer_fanout: bool = False,
) -> dict[str, Any]:
    created = 0
    skipped = 0
    degrade_reasons: list[dict[str, Any]] = []
    events = list_events_by_ids(event_ids, **({"session": session} if session is not None else {}))
    deferred_fanout: list[dict[str, Any]] = []
    session_kwargs = {"session": session} if session is not None else {}

    for event in events:
        for row in _direct_stock_targets_for_event(event["event_id"], **session_kwargs):
            if _impact_exists(event["event_id"], row["ts_code"], **session_kwargs):
                skipped += 1
                continue
            if checkpoint is not None:
                checkpoint("event_workflow.impacts.before_persist")
            inserted = _insert_event_impact(
                event=event,
                ts_code=row["ts_code"],
                stock_name=row.get("stock_name"),
                mapping_conf=mapping_confidence_for_source(row.get("source"), direct=True),
                impact_level="direct",
                impact_path=f"{event.get('event_title')} -> direct news link -> {row['ts_code']}",
                reasoning="来源新闻已直接标注该 A 股代码；巨潮公告按官方公司公告处理。",
                risks="直接关联只说明事件与该公司相关，方向和幅度仍需结合公告正文、行情与基本面二次确认。",
                checkpoint=checkpoint,
                session=session,
                defer_fanout=defer_fanout,
            )
            if defer_fanout and inserted is not None:
                deferred_fanout.append(inserted)
            created += 1

        try:
            topics = _parse_topics(event.get("affected_topics"))
        except Exception as exc:  # noqa: BLE001 - DE-FAB(T6)：parse 失败显式记降级、不静默空；direct 影响不阻断
            degrade_reasons.append({"stage": "parse_topics", "event_id": event.get("event_id"), "error": str(exc)[:200]})
            topics = []
        # C-3 洞二:hint-only topic 集(extractor 记进 event metadata)+ 事件 severity 白名单判定
        hint_only_topics = _hint_only_topic_set(event.get("metadata"))
        severity_qualified = str(event.get("event_type") or "") in scoring.EVENT_FANOUT_SEVERITY_WHITELIST
        candidates = candidate_impacts_for_topics(topics, limit_per_topic=8)
        for row in candidates:
            if _impact_exists(event["event_id"], row["ts_code"], **session_kwargs):
                skipped += 1
                continue
            if checkpoint is not None:
                checkpoint("event_workflow.impacts.before_persist")
            hint_only = str(row.get("topic") or "") in hint_only_topics
            # 修复车C DF-4:缺 relation_strength 走有出处 scoring 常量(原内联 or 0.5 无出处,
            # 且 or 会把真实 0 强度吞成 0.5——is None 口径保 0 值)
            relation_strength = row.get("relation_strength")
            mapping_conf = (
                float(relation_strength)
                if relation_strength is not None
                else scoring.EVENT_TOPIC_MAPPING_DEFAULT_STRENGTH
            )
            if hint_only:
                # 洞二落库门:hint-only 降档——mapping_confidence 打折(×0.6 封顶 secondary·恒不 direct)
                mapping_conf = mapping_conf * scoring.EVENT_HINT_ONLY_MAPPING_DISCOUNT
            topic_seg = f"{row.get('topic')}[hint]" if hint_only else str(row.get("topic"))
            inserted = _insert_event_impact(
                event=event,
                ts_code=row["ts_code"],
                stock_name=row.get("stock_name"),
                mapping_conf=mapping_conf,
                impact_level=_mapping_impact_level(mapping_conf),
                impact_path=f"{event.get('event_title')} -> {topic_seg} / {row.get('industry_chain_node')} -> {row.get('stock_name')}",
                reasoning=row.get("evidence"),
                risks="映射来自人工维护 YAML，需结合公告/行情二次确认。",
                # C-0f ① 影子标记:PROPOSED mapping 的影响进验证链但不进用户链(扇出/读点凭此过滤)
                mapping_status=str(row.get("status") or "ACTIVE"),
                hint_only=hint_only,
                severity_qualified=severity_qualified,
                # K-4 裁定① A 案:metadata.mapping_id ← a_share_mappings.id——corroborated 与
                # hint-only 同在本循环(都按 mapping 行迭代),一处传参两路径都带;direct 直连不带
                mapping_id=row.get("id"),
                checkpoint=checkpoint,
                session=session,
                defer_fanout=defer_fanout,
            )
            if defer_fanout and inserted is not None:
                deferred_fanout.append(inserted)
            created += 1
    result = {"created": created, "skipped": skipped, "degraded": bool(degrade_reasons), "degrade_reasons": degrade_reasons}
    if defer_fanout:
        result["_deferred_fanout"] = deferred_fanout
    return result


def _direct_stock_targets_for_event(event_id: str, *, session: Any | None = None) -> list[dict[str, Any]]:
    return pg_direct_stock_targets_for_event(event_id, **({"session": session} if session is not None else {}))


def _event_source_profile(event_id: str, *, session: Any | None = None) -> dict[str, Any]:
    return pg_event_source_profile(event_id, **({"session": session} if session is not None else {}))


def _mapping_impact_level(mapping_conf: float) -> str:
    if mapping_conf >= scoring.EVENT_WORKFLOW_DIRECT_MAPPING_CONFIDENCE:
        return "direct"
    if mapping_conf >= scoring.EVENT_WORKFLOW_SECONDARY_MAPPING_CONFIDENCE:
        return "secondary"
    return "weak"


def _stock_name(ts_code: str) -> str | None:
    return stock_name_pg(ts_code)


def _impact_exists(event_id: str, ts_code: str, *, session: Any | None = None) -> bool:
    return pg_event_impact_exists(event_id, ts_code, **({"session": session} if session is not None else {}))


def _hint_only_topic_set(metadata: object) -> set[str]:
    """event metadata(JSONB dict 或 str 两态)→ hint_only_topics 集;坏形状按空处理(不阻断)。"""
    meta: Any = metadata
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except Exception:  # noqa: BLE001
            return set()
    if not isinstance(meta, dict):
        return set()
    return {str(topic) for topic in (meta.get("hint_only_topics") or []) if topic}


def _insert_event_impact(
    *,
    event: dict[str, Any],
    ts_code: str,
    stock_name: str | None,
    mapping_conf: float,
    impact_level: str,
    impact_path: str,
    reasoning: str | None,
    risks: str,
    mapping_status: str | None = None,
    hint_only: bool = False,
    severity_qualified: bool = False,
    mapping_id: str | None = None,
    checkpoint: Callable[[str], None] | None = None,
    session: Any | None = None,
    defer_fanout: bool = False,
) -> dict[str, Any] | None:
    source_profile = _event_source_profile(event["event_id"], session=session)
    confidence = compute_event_confidence(
        source_confidence=float(source_profile.get("confidence") or event.get("final_confidence") or scoring.EVENT_WORKFLOW_CONFIDENCE_FALLBACK),
        extraction_confidence=float(event.get("event_confidence") or scoring.EVENT_WORKFLOW_CONFIDENCE_FALLBACK),
        mapping_confidence=mapping_conf,
    )
    confidence["source"] = source_profile
    if checkpoint is not None:
        checkpoint("event_workflow.impacts.before_insert")
    payload = {
        "event_id": event["event_id"],
        "ts_code": ts_code.upper(),
        "stock_name": stock_name,
        "impact_direction": event.get("polarity") if event.get("polarity") in ("positive", "negative", "neutral", "mixed") else "mixed",
        "impact_level": impact_level,
        "impact_path": impact_path,
        "mapping_confidence": mapping_conf,
        "final_confidence": confidence["final_confidence"],
        "market_validation": pending_market_validation(),
        "reasoning": reasoning,
        "risks": risks,
        # mapping_status 仅映射链影响携带(direct 新闻直连影响不带·恒可告警);
        # 'PROPOSED' = 影子影响(进 ts_event_returns/C-2·不扇出 EVENT_HIT·用户读点过滤)
        # C-3 洞二:hint_only 影响带扇出门标记——severity_qualified(财报/重大政策)才 EVENT_HIT
        "metadata": {
            "source": "event_driven_news_workflow",
            **({"mapping_status": mapping_status} if mapping_status else {}),
            **({"hint_only": True, "severity_qualified": bool(severity_qualified)} if hint_only else {}),
            # K-4:mapping 溯源(/events/chains 读点·存量 legacy 行无此键=契约 null)
            **({"mapping_id": str(mapping_id)} if mapping_id else {}),
        },
    }
    inserted = pg_insert_event_impact(
        payload,
        **({"session": session, "fanout": not defer_fanout} if session is not None else {}),
    )
    if not inserted or not inserted.get("id") or not inserted.get("_fanout_eligible"):
        return None
    return {"impact_id": int(inserted["id"]), "row": payload}


def _save_event_report(
    impacts: dict[str, Any],
    *,
    event_ids: list[str] | None = None,
    degrade_reasons: list[dict[str, Any]] | None = None,
    family_id: int | None,
    user_id: int | None,
    account_id: int | None,
    checkpoint: Callable[[str], None] | None = None,
) -> dict[str, Any] | None:
    rows = list_recent_event_impacts_for_report(event_ids=event_ids, limit=30)
    data_quality = assess_required_datasets(["daily", "daily_basic"], as_of=datetime.now().date())
    lines = [f"# 全球事件驱动 A 股研报 - {datetime.now().strftime('%Y-%m-%d %H:%M')}", ""]
    lines.append(f"- 本轮新增影响记录：{impacts.get('created', 0)}")
    if degrade_reasons:
        stages = sorted({str(item.get("stage")) for item in degrade_reasons})
        lines.append(
            f"- ⚠️ 本轮降级：{len(degrade_reasons)} 条（{', '.join(stages)}）"
            "——部分事件抽取/主题解析失败，已如实标记，非“无事件”。"
        )
    lines.append(f"- 数据质量门禁：{data_quality.get('status')} / {data_quality.get('grade')}")
    if data_quality.get("reasons"):
        lines.append(f"- 数据质量原因：{'; '.join(data_quality.get('reasons') or [])}")
    lines.append("")
    if not rows:
        lines.append("暂无可映射事件。")
    else:
        for row in rows:
            lines.append(
                f"- **{row['event_title']}** [{row['event_type']}/{row['polarity']}] "
                f"-> {row['stock_name']}({row['ts_code']})，{row['impact_level']}，"
                f"置信度 {float(row['final_confidence'] or 0):.2f}"
            )
            lines.append(f"  - 路径：{row['impact_path']}")
            lines.append(f"  - 风险：{row['risks']}")
    if checkpoint is not None:
        checkpoint("event_workflow.report.before_persist")
    record = save_report(
        report_type="event_driven",
        title=f"全球事件驱动 A 股研报 - {datetime.now().strftime('%Y-%m-%d')}",
        content_markdown="\n".join(lines),
        directory="event_driven",
        filename_hint=f"event_driven_{datetime.now().strftime('%Y%m%d_%H%M%S')}",
        family_id=family_id,
        user_id=user_id,
        account_id=account_id,
    )
    return {
        "report_id": record["id"],
        "file_path": record.get("file_path"),
        "grade": data_quality.get("grade"),
        "data_quality": data_quality,
    }


def _parse_topics(value: object) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if item]
    if not value:
        return []
    # DE-FAB(T6)：坏 JSON 不再静默吞成 []——上抛给 create_impacts_for_events 记显式降级信号(不造假空)。
    parsed = json.loads(str(value))
    if isinstance(parsed, list):
        return [str(item) for item in parsed if item]
    return []
