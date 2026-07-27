from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from src.domain.news_event import EventNarrative
from src.infrastructure.postgres import execute, fetch_all, fetch_page, fetch_val


NARRATIVE_RULE_VERSION = "event_narrative_rules_v1"
DEFAULT_GROUP_WINDOW_DAYS = 7

_IMPACT_RANKS = {
    "L3": 1,
    "L2": 2,
    "L1": 3,
    "LOW": 1,
    "WEAK": 1,
    "MEDIUM": 2,
    "MID": 2,
    "HIGH": 3,
    "STRONG": 3,
    "MAJOR": 4,
    "CRITICAL": 4,
}


def _table_exists(table_name: str) -> bool:
    return bool(fetch_val("SELECT to_regclass(:table_name)", {"table_name": f"public.{table_name}"}))


def _impact_table_name() -> str:
    return "event_stock_impacts"


def _json_load(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(str(value))
    except (TypeError, ValueError):
        return default


def _json_dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _as_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed


def _as_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if result < 0 or result > 1:
        return None
    return result


def _decimal_3(value: float | None) -> Decimal | None:
    if value is None:
        return None
    return Decimal(str(round(min(max(value, 0.0), 1.0), 3)))


def _first_topic(row: dict[str, Any]) -> str:
    topics = _json_load(row.get("affected_topics"), [])
    if isinstance(topics, list):
        for topic in topics:
            text = str(topic or "").strip()
            if text:
                return text
    event_type = str(row.get("event_type") or "").strip()
    return event_type or "general"


def _window_start(value: datetime | None, *, window_days: int) -> datetime:
    base = value or datetime.now(timezone.utc)
    if base.tzinfo is None:
        base = base.replace(tzinfo=timezone.utc)
    ordinal = base.toordinal()
    bucket_start = ordinal - (ordinal % max(int(window_days), 1))
    return datetime.fromordinal(bucket_start).replace(tzinfo=base.tzinfo)


def _slug_for(topic: str, event_type: str, window_start: datetime) -> str:
    seed = f"{topic}|{event_type}|{window_start.date().isoformat()}"
    digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:12]
    safe_topic = re.sub(r"[^a-zA-Z0-9]+", "-", topic.lower()).strip("-")[:48] or "topic"
    return f"rule-{window_start.date().isoformat()}-{safe_topic}-{digest}"


def _impact_rank(value: Any) -> int:
    return _IMPACT_RANKS.get(str(value or "").strip().upper(), 0)


def _highest_impact(rows: list[dict[str, Any]]) -> str | None:
    levels = [row.get("event_level") for row in rows if row.get("event_level")]
    if not levels:
        return None
    # The label is returned verbatim; the secondary lexical key makes unknown
    # labels deterministic without allowing them to outrank L1/L2/L3.
    return str(max(levels, key=lambda value: (_impact_rank(value), str(value).casefold(), str(value))))


def _clamped_average(values: list[float]) -> float | None:
    if not values:
        return None
    return min(max(sum(values) / len(values), 0.0), 1.0)


def run_event_narrative_grouping(
    *,
    limit: int = 500,
    window_days: int = DEFAULT_GROUP_WINDOW_DAYS,
) -> dict[str, Any]:
    rows = fetch_all(
        """
        SELECT event_id, event_title, event_summary, event_type, event_level,
               event_time, final_confidence, affected_topics, created_at
        FROM event_records
        ORDER BY COALESCE(event_time, created_at) DESC
        LIMIT :limit
        """,
        {"limit": int(limit)},
    )
    grouped: dict[tuple[str, str, datetime], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        event_time = _as_datetime(row.get("event_time") or row.get("created_at"))
        topic = _first_topic(row)
        event_type = str(row.get("event_type") or "general").strip() or "general"
        grouped[(topic, event_type, _window_start(event_time, window_days=window_days))].append(row)

    written = 0
    for (topic, event_type, window_start), members in grouped.items():
        member_ids = [str(member["event_id"]) for member in members if member.get("event_id")]
        if not member_ids:
            continue
        times = [
            parsed
            for parsed in (_as_datetime(member.get("event_time") or member.get("created_at")) for member in members)
            if parsed is not None
        ]
        confidences = [
            confidence
            for confidence in (_as_float(member.get("final_confidence")) for member in members)
            if confidence is not None
        ]
        titles = [str(member.get("event_title") or "").strip() for member in members if str(member.get("event_title") or "").strip()]
        name = topic if topic != event_type else event_type
        if topic != event_type:
            name = f"{topic} / {event_type}"
        summary_titles = "；".join(titles[:3])
        summary = f"{topic}：{summary_titles}" if summary_titles else f"{topic} 相关事件链"
        execute(
            """
            INSERT INTO event_narratives (
                slug, name, summary, category, time_start, time_end,
                impact_level, confidence, member_event_ids, tagged_by,
                audit_id, status, created_at, updated_at
            )
            VALUES (
                :slug, :name, :summary, :category, :time_start, :time_end,
                :impact_level, :confidence, CAST(:member_event_ids AS json), 'RULE',
                :audit_id, 'ACTIVE', now(), now()
            )
            ON CONFLICT (slug) DO UPDATE SET
                name = EXCLUDED.name,
                summary = EXCLUDED.summary,
                category = EXCLUDED.category,
                time_start = EXCLUDED.time_start,
                time_end = EXCLUDED.time_end,
                impact_level = EXCLUDED.impact_level,
                confidence = EXCLUDED.confidence,
                member_event_ids = EXCLUDED.member_event_ids,
                tagged_by = 'RULE',
                audit_id = EXCLUDED.audit_id,
                status = 'ACTIVE',
                updated_at = now()
            """,
            {
                "slug": _slug_for(topic, event_type, window_start),
                "name": name,
                "summary": summary,
                "category": event_type,
                "time_start": min(times) if times else window_start,
                "time_end": max(times) if times else window_start + timedelta(days=max(int(window_days), 1)),
                "impact_level": _highest_impact(members),
                "confidence": _decimal_3(_clamped_average(confidences)),
                "member_event_ids": _json_dump(member_ids),
                "audit_id": NARRATIVE_RULE_VERSION,
            },
        )
        written += 1
    return {
        "ok": True,
        "rule_version": NARRATIVE_RULE_VERSION,
        "event_count": len(rows),
        "groups_written": written,
        "window_days": int(window_days),
    }


def list_event_chains(
    *,
    limit: int = 20,
    offset: int = 0,
    ts_code: str | None = None,
    theme: str | None = None,
    min_confidence: float | None = None,
) -> dict[str, Any]:
    impact_table = _impact_table_name()
    where = ["n.status = 'ACTIVE'"]
    params: dict[str, Any] = {}
    if min_confidence is not None:
        where.append("n.confidence >= :min_confidence")
        params["min_confidence"] = float(min_confidence)
    if ts_code:
        where.append(
            # C-0f-LEAK-FIX:外层 event-chain 按票过滤的 EXISTS 也要堵影子——否则事件行会因
            # PROPOSED impact 存在而出现(同 impacts.py 五口范式;本文件两条查询·堵一漏一的教训)
            f"""
            EXISTS (
                SELECT 1
                FROM json_array_elements_text(n.member_event_ids) AS member(event_id)
                JOIN {impact_table} i ON i.event_id = member.event_id
                WHERE i.ts_code = :ts_code
                  AND (i.metadata->>'mapping_status') IS DISTINCT FROM 'PROPOSED'
            )
            """
        )
        params["ts_code"] = ts_code.upper()
    if theme:
        params["theme"] = theme
        news_theme_clause = ""
        if _table_exists("news_theme_tags") and _table_exists("themes"):
            # tenant-ok: event-chain theme filter reads public news theme tags; USER themes are not authored here.
            news_theme_clause = """
                OR EXISTS (
                    SELECT 1
                    FROM event_source_links l
                    JOIN news_theme_tags nt ON nt.news_id = l.news_id
                    JOIN themes t ON t.id = nt.theme_id
                    WHERE l.event_id = e.event_id AND lower(t.slug) = lower(:theme)
                )
            """
        where.append(
            f"""
            EXISTS (
                SELECT 1
                FROM json_array_elements_text(n.member_event_ids) AS member(event_id)
                JOIN event_records e ON e.event_id = member.event_id
                WHERE lower(COALESCE(e.event_type, '')) = lower(:theme)
                   OR EXISTS (
                       SELECT 1
                       FROM jsonb_array_elements_text(
                           CASE
                               WHEN jsonb_typeof(e.affected_topics) = 'array' THEN e.affected_topics
                               ELSE '[]'::jsonb
                           END
                       ) AS topic(value)
                       WHERE lower(topic.value) = lower(:theme)
                   )
                   {news_theme_clause}
            )
            """
        )
    where_sql = " AND ".join(where)
    page = fetch_page(
        f"""
        SELECT n.*
        FROM event_narratives n
        WHERE {where_sql}
        ORDER BY COALESCE(n.confidence, 0) DESC, n.time_end DESC NULLS LAST, n.id DESC
        LIMIT :limit OFFSET :offset
        """,
        f"""
        SELECT COUNT(*)
        FROM event_narratives n
        WHERE {where_sql}
        """,
        params,
        limit=limit,
        offset=offset,
        max_limit=100,
    )
    # DM news/event: event_narratives base rows via typed EventNarrative (dynamic WHERE +
    # fetch_page pagination/count kept); to_dict() == dict(row), so chain assembly is unchanged.
    page_rows = [EventNarrative.from_row(row).to_dict() for row in page["rows"]]
    rows = _assemble_chain_rows(page_rows, impact_table=impact_table, requested_ts_code=ts_code)
    return {
        "rows": rows,
        "total": page["total"],
        "limit": page["limit"],
        "offset": page["offset"],
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def _assemble_chain_rows(
    narratives: list[dict[str, Any]],
    *,
    impact_table: str,
    requested_ts_code: str | None,
) -> list[dict[str, Any]]:
    narrative_members: dict[int, list[str]] = {}
    event_ids: list[str] = []
    for narrative in narratives:
        member_ids = [str(value) for value in _json_load(narrative.get("member_event_ids"), []) if str(value)]
        narrative_members[int(narrative["id"])] = member_ids
        event_ids.extend(member_ids)
    unique_event_ids = sorted(set(event_ids))
    events_by_id = _load_events(unique_event_ids)
    citations_by_event = _load_citations(unique_event_ids)
    targets_by_event = _load_targets(unique_event_ids, impact_table=impact_table, requested_ts_code=requested_ts_code)

    rows: list[dict[str, Any]] = []
    for narrative in narratives:
        audit_id = narrative.get("audit_id")
        member_ids = narrative_members.get(int(narrative["id"]), [])
        narrative_citations = _dedupe_citations(
            [
                {**citation, "audit_id": audit_id}
                for event_id in member_ids
                for citation in citations_by_event.get(event_id, [])
            ]
        )
        catalysts = []
        edges = []
        for event_id in member_ids:
            event = events_by_id.get(event_id)
            if not event:
                continue
            event_citations = [
                {**citation, "audit_id": audit_id}
                for citation in citations_by_event.get(event_id, [])
            ]
            event_targets = [
                {**target, "audit_id": audit_id, "citations": event_citations}
                for target in targets_by_event.get(event_id, [])
            ]
            catalyst_id = f"catalyst:{event_id}"
            catalysts.append(
                {
                    "id": catalyst_id,
                    "event_id": event_id,
                    "title": event.get("event_title"),
                    "summary": event.get("event_summary"),
                    "event_type": event.get("event_type"),
                    "impact_level": event.get("event_level"),
                    "confidence": _as_float(event.get("final_confidence")),
                    "occurred_at": _iso(event.get("event_time")),
                    "affected_topics": _json_load(event.get("affected_topics"), []),
                    "citations": event_citations,
                    "targets": event_targets,
                }
            )
            edges.append(
                {
                    "from": f"narrative:{narrative['id']}",
                    "to": catalyst_id,
                    "type": "contains",
                    "confidence": _as_float(event.get("final_confidence")),
                    "audit_id": audit_id,
                    "citations": event_citations,
                }
            )
            for target in event_targets:
                edges.append(
                    {
                        "from": catalyst_id,
                        "to": target["id"],
                        "type": "impacts",
                        "confidence": target.get("confidence"),
                        "audit_id": audit_id,
                        "citations": event_citations,
                    }
                )
        rows.append(
            {
                "id": f"narrative:{narrative['id']}",
                "narrative": {
                    "id": narrative.get("id"),
                    "slug": narrative.get("slug"),
                    "name": narrative.get("name"),
                    "summary": narrative.get("summary"),
                    "category": narrative.get("category"),
                    "time_start": _iso(narrative.get("time_start")),
                    "time_end": _iso(narrative.get("time_end")),
                    "impact_level": narrative.get("impact_level"),
                    "confidence": _as_float(narrative.get("confidence")),
                    "tagged_by": narrative.get("tagged_by"),
                    "audit_id": audit_id,
                    "citations": narrative_citations,
                },
                "catalysts": catalysts,
                "targets": [target for catalyst in catalysts for target in catalyst.get("targets", [])],
                "edges": edges,
            }
        )
    return rows


def _load_events(event_ids: list[str]) -> dict[str, dict[str, Any]]:
    if not event_ids:
        return {}
    rows = fetch_all(
        """
        SELECT event_id, event_title, event_summary, event_type, event_level,
               event_time, final_confidence, affected_topics
        FROM event_records
        WHERE event_id = ANY(:event_ids)
        """,
        {"event_ids": event_ids},
    )
    return {str(row["event_id"]): row for row in rows}


def _load_citations(event_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    if not event_ids:
        return {}
    rows = fetch_all(
        """
        SELECT l.event_id, l.news_id, l.legacy_news_id, l.source_role,
               l.similarity_score, l.source AS link_source, l.source_type,
               a.title, a.source AS news_source, a.url, a.published_at
        FROM event_source_links l
        LEFT JOIN news_articles a ON a.id = l.news_id
        WHERE l.event_id = ANY(:event_ids)
        ORDER BY l.event_id, COALESCE(l.similarity_score, 0) DESC, l.id DESC
        """,
        {"event_ids": event_ids},
    )
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        citation = {
            "news_id": row.get("news_id"),
            "raw_news_id": row.get("legacy_news_id"),
            "source_role": row.get("source_role"),
            "similarity_score": _as_float(row.get("similarity_score")),
            "source_type": row.get("source_type"),
            "title": row.get("title"),
            "source": row.get("news_source") or row.get("link_source"),
            "url": row.get("url"),
            "published_at": _iso(row.get("published_at")),
        }
        grouped[str(row["event_id"])].append(citation)
    return grouped


def _load_targets(
    event_ids: list[str],
    *,
    impact_table: str,
    requested_ts_code: str | None,
) -> dict[str, list[dict[str, Any]]]:
    if not event_ids:
        return {}
    # C-0f ① 泄露堵(用户事件叙事):影子影响行本身不出 targets(LATERAL ACTIVE-only 只保 m.* 为空,
    # i.ts_code 仍会露出 → 必须在 impact 行级过滤)
    where = ["i.event_id = ANY(:event_ids)", "(i.metadata->>'mapping_status') IS DISTINCT FROM 'PROPOSED'"]
    params: dict[str, Any] = {"event_ids": event_ids}
    if requested_ts_code:
        where.append("i.ts_code = :ts_code")
        params["ts_code"] = requested_ts_code.upper()
    rows = fetch_all(
        f"""
        SELECT i.id, i.event_id, i.ts_code, i.stock_name, i.impact_direction,
               i.impact_level, i.mapping_confidence, i.final_confidence, i.metadata,
               m.topic, m.industry_chain_node, m.relation_type, m.relation_strength,
               m.evidence, m.evidence_source
        FROM {impact_table} i
        JOIN event_records e ON e.event_id = i.event_id
        LEFT JOIN LATERAL (
            SELECT mapping.*
            FROM a_share_mappings mapping
            WHERE mapping.ts_code = i.ts_code
              AND mapping.status = 'ACTIVE'
              AND (
                  lower(mapping.topic) = lower(COALESCE(e.event_type, ''))
                  OR EXISTS (
                      SELECT 1
                      FROM jsonb_array_elements_text(
                          CASE
                              WHEN jsonb_typeof(e.affected_topics) = 'array' THEN e.affected_topics
                              ELSE '[]'::jsonb
                          END
                      ) AS topic(value)
                      WHERE lower(topic.value) = lower(mapping.topic)
                  )
              )
            ORDER BY COALESCE(mapping.relation_strength, 0) DESC, mapping.updated_at DESC NULLS LAST
            LIMIT 1
        ) m ON TRUE
        WHERE {" AND ".join(where)}
        ORDER BY COALESCE(i.final_confidence, 0) DESC, i.id DESC
        """,
        params,
    )
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        target_id = f"target:{row.get('event_id')}:{row.get('ts_code')}"
        impact_meta = _json_load(row.get("metadata"), {})
        grouped[str(row["event_id"])].append(
            {
                "id": target_id,
                "event_id": row.get("event_id"),
                "ts_code": row.get("ts_code"),
                "stock_name": row.get("stock_name"),
                "impact_direction": row.get("impact_direction"),
                "impact_level": row.get("impact_level"),
                "confidence": _as_float(row.get("final_confidence") or row.get("mapping_confidence")),
                # K-4:mapping 可见性增补(契约 optional)——mapping_confidence 现成列直取;
                # mapping_id 读 impact metadata(C-3 后写入·存量 legacy 行无此键 → null)
                "mapping_confidence": _as_float(row.get("mapping_confidence")),
                "mapping_id": impact_meta.get("mapping_id") if isinstance(impact_meta, dict) else None,
                "path": {
                    "topic": row.get("topic"),
                    "industry_chain_node": row.get("industry_chain_node"),
                    "relation_type": row.get("relation_type"),
                    "relation_strength": _as_float(row.get("relation_strength")),
                    "evidence": row.get("evidence"),
                    "evidence_source": row.get("evidence_source"),
                },
            }
        )
    return grouped


def _dedupe_citations(citations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[Any, Any, Any]] = set()
    deduped: list[dict[str, Any]] = []
    for citation in citations:
        key = (citation.get("news_id"), citation.get("raw_news_id"), citation.get("url"))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(citation)
    return deduped


def _iso(value: Any) -> str | None:
    parsed = _as_datetime(value)
    if parsed is None:
        return None
    return parsed.isoformat()
