from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from sqlalchemy import text

from src.infrastructure.postgres import execute, fetch_all, fetch_one_returning, fetch_val

logger = logging.getLogger(__name__)
from src.services.shared.confidence_engine import SOURCE_PROFILES
from src.services.event_query.common import _source_priority_case

__all__ = [
    'list_event_impacts',
    'list_event_impacts_for_factor_stats',
    'load_candidate_event_impacts',
    'update_event_market_validation',
    'direct_stock_targets_for_event',
    'event_source_profile',
    'stock_name_pg',
    'event_impact_exists',
    'insert_event_impact',
    'fanout_event_hit',
    'list_recent_event_impacts_for_report',
    'normalize_event_ids',
]


def list_event_impacts(
    *,
    ts_code: str | None = None,
    limit: int = 50,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
) -> list[dict[str, Any]]:
    source_priority_sql = _source_priority_case("l")
    # C-0f ① 泄露堵(面向用户:事件链/个股页 API):PROPOSED mapping 的影子影响不出用户读点
    where: list[str] = ["(i.metadata->>'mapping_status') IS DISTINCT FROM 'PROPOSED'"]
    params: dict[str, Any] = {"limit": limit}
    if ts_code:
        where.append("i.ts_code = :ts_code")
        params["ts_code"] = ts_code.upper()
    if window_start is not None:
        where.append("COALESCE(e.event_time, i.created_at) >= :window_start")
        params["window_start"] = window_start
    if window_end is not None:
        where.append("COALESCE(e.event_time, i.created_at) < :window_end")
        params["window_end"] = window_end
    where_sql = "WHERE " + " AND ".join(where) if where else ""
    sql = f"""
        WITH impact_rows AS (
            SELECT i.*, e.event_title, e.event_summary, e.event_type,
                   e.polarity, e.event_time
            FROM event_stock_impacts i
            JOIN event_records e ON e.event_id = i.event_id
            {where_sql}
            ORDER BY COALESCE(i.final_confidence, 0) DESC, i.id DESC
            LIMIT :limit
        ),
        src AS (
            SELECT l.event_id,
                   string_agg(DISTINCT CAST(l.source AS VARCHAR), ',') AS sources,
                   MAX({source_priority_sql}) AS source_priority
            FROM event_source_links l
            JOIN (SELECT DISTINCT event_id FROM impact_rows) selected ON selected.event_id = l.event_id
            GROUP BY l.event_id
        )
        SELECT i.*, src.sources, src.source_priority
        FROM impact_rows i
        LEFT JOIN src ON src.event_id = i.event_id
        ORDER BY COALESCE(i.final_confidence, 0) DESC, i.id DESC
    """
    return fetch_all(sql, params)


def list_event_impacts_for_factor_stats(
    *,
    ts_code: str | None = None,
    days: int = 365,
    limit: int = 5000,
) -> list[dict[str, Any]]:
    source_priority_sql = _source_priority_case("l")
    where = [
        "i.market_validation IS NOT NULL",
        "i.market_validation <> '{}'::jsonb",
        "i.effective_time >= now() - (CAST(:days AS integer) * INTERVAL '1 day')",
    ]
    params: dict[str, Any] = {"days": int(days), "limit": int(limit)}
    if ts_code:
        where.append("i.ts_code = :ts_code")
        params["ts_code"] = ts_code.upper()
    return fetch_all(
        f"""
        WITH selected_impacts AS MATERIALIZED (
            SELECT i.id, i.ts_code, i.stock_name, i.impact_direction, i.impact_level,
                   i.final_confidence, i.market_validation, i.created_at,
                   i.event_id, i.effective_time
            FROM event_stock_impacts i
            WHERE {" AND ".join(where)}
            ORDER BY i.effective_time DESC, i.id DESC
            LIMIT :limit
        ),
        src AS (
            SELECT l.event_id,
                   string_agg(DISTINCT CAST(l.source AS VARCHAR), ',') AS sources,
                   string_agg(DISTINCT CAST(l.source_type AS VARCHAR), ',') AS source_types,
                   MAX({source_priority_sql}) AS source_priority
            FROM event_source_links l
            JOIN (SELECT DISTINCT event_id FROM selected_impacts) selected ON selected.event_id = l.event_id
            GROUP BY l.event_id
        )
        SELECT i.id, i.ts_code, i.stock_name, i.impact_direction, i.impact_level,
               i.final_confidence, i.market_validation, i.created_at,
               e.event_id, e.event_type, e.event_title, e.polarity, e.event_time,
               src.sources, src.source_types, src.source_priority
        FROM selected_impacts i
        JOIN event_records e ON e.event_id = i.event_id
        LEFT JOIN src ON src.event_id = i.event_id
        ORDER BY i.effective_time DESC, i.id DESC
        """,
        params,
    )


def load_candidate_event_impacts(
    *,
    limit: int = 500,
    force: bool = False,
    days: int | None = None,
) -> list[dict[str, Any]]:
    # C-0f ① 验证链读点(market_validator → ts_event_returns → C-2 样本):
    # 刻意不过滤 mapping_status——PROPOSED 影子影响必须进验证链,这是破鸡生蛋死结的入口。
    where_parts: list[str] = []
    params: dict[str, Any] = {"limit": int(limit)}
    if not force:
        where_parts.append(
            """
            (i.market_validation IS NULL
             OR i.market_validation = '{}'::jsonb
             OR COALESCE(i.market_validation->>'status', '') IN ('pending', 'partial', 'insufficient_data'))
            """
        )
    if days is not None:
        where_parts.append("COALESCE(e.event_time, i.created_at) >= now() - (CAST(:days AS integer) * INTERVAL '1 day')")
        params["days"] = int(days)
    where = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""
    order_by = (
        "i.id DESC"
        if force
        else """
                    CASE COALESCE(i.market_validation->>'status', '')
                        WHEN '' THEN 0
                        WHEN 'pending' THEN 0
                        WHEN 'insufficient_data' THEN 2
                        WHEN 'partial' THEN 3
                        ELSE 4
                    END,
                    COALESCE(e.event_time, i.created_at) ASC,
                    i.id ASC
                """
    )
    return fetch_all(
        f"""
        SELECT i.*, e.event_time
        FROM event_stock_impacts i
        JOIN event_records e ON e.event_id = i.event_id
        {where}
        ORDER BY {order_by}
        LIMIT :limit
        """,
        params,
    )


def update_event_market_validation(impact_id: int, validation: dict[str, Any], final_confidence: float) -> None:
    execute(
        """
        UPDATE event_stock_impacts
        SET market_validation = CAST(:market_validation AS jsonb),
            final_confidence = :final_confidence,
            updated_at = now()
        WHERE id = :impact_id
        """,
        {
            "impact_id": int(impact_id),
            "market_validation": json.dumps(validation, ensure_ascii=False, default=str),
            "final_confidence": final_confidence,
        },
    )


def direct_stock_targets_for_event(event_id: str, *, session: Any | None = None) -> list[dict[str, Any]]:
    sql = """
        SELECT DISTINCT
               l.source,
               a.source_confidence,
               sl.ts_code,
               COALESCE(sl.stock_name, sm.name) AS stock_name
        FROM event_source_links l
        JOIN news_articles a ON a.id = l.news_id
        JOIN news_stock_links sl ON sl.news_id = a.id
        LEFT JOIN stock_metadata sm ON sm.ts_code = sl.ts_code
        WHERE l.event_id = :event_id
          AND COALESCE(a.source_status, 'ACTIVE') <> 'RETRACTED'
          AND COALESCE(sl.metadata->>'ambiguous_unresolved', 'false') <> 'true'
          AND COALESCE(sl.metadata->>'llm_rejected', 'false') <> 'true'
        ORDER BY sl.ts_code
    """
    params = {"event_id": event_id}
    if session is not None:
        return [dict(row) for row in session.execute(text(sql), params).mappings().all()]
    return fetch_all(sql, params)


def event_source_profile(event_id: str, *, session: Any | None = None) -> dict[str, Any]:
    source_priority_sql = _source_priority_case("l")
    sql = f"""
        SELECT l.source,
               COALESCE(a.source_confidence, a.credibility_score) AS confidence,
               {source_priority_sql} AS priority
        FROM event_source_links l
        LEFT JOIN news_articles a ON a.id = l.news_id
        WHERE l.event_id = :event_id
        ORDER BY priority DESC
        LIMIT 1
    """
    params = {"event_id": event_id}
    rows = (
        [dict(row) for row in session.execute(text(sql), params).mappings().all()]
        if session is not None
        else fetch_all(sql, params)
    )
    if not rows:
        return {"source": None, "confidence": None, "priority": 0, "tier": "unknown"}
    row = dict(rows[0])
    source = row.get("source")
    profile = SOURCE_PROFILES.get(str(source or ""), {})
    # DF-5(结构收敛车):未知来源末端兜底 or 0.60 删——row 与 profile 均无置信度时诚实 None
    # (同函数「无 rows→confidence=None」口径);priority 的 or 10 为排序中性缺省·非置信语义,保留
    raw_confidence = row.get("confidence") or profile.get("confidence")
    return {
        "source": source,
        "confidence": float(raw_confidence) if raw_confidence is not None else None,
        "priority": int(row.get("priority") or profile.get("priority") or 10),
        "tier": str(profile.get("tier") or "unknown"),
    }


def stock_name_pg(ts_code: str) -> str | None:
    name = fetch_val(
        "SELECT name FROM stock_metadata WHERE ts_code = :ts_code LIMIT 1",
        {"ts_code": ts_code.upper()},
    )
    return str(name) if name else None


def event_impact_exists(event_id: str, ts_code: str, *, session: Any | None = None) -> bool:
    sql = """
        SELECT 1
        FROM event_stock_impacts
        WHERE event_id = :event_id AND ts_code = :ts_code
        LIMIT 1
    """
    params = {"event_id": event_id, "ts_code": ts_code.upper()}
    exists = (
        session.execute(text(sql), params).scalar_one_or_none()
        if session is not None
        else fetch_val(sql, params)
    )
    return bool(exists)


# 修复车 DI-1:A 股 6 位码 + 沪深京后缀;港股形五位码(01777.SZ/08299.SH)曾混入 194 行(存量清归 Codex)
_A_SHARE_TS_CODE = re.compile(r"^\d{6}\.(SH|SZ|BJ)$")


def insert_event_impact(
    row: dict[str, Any],
    *,
    session: Any | None = None,
    fanout: bool = True,
) -> dict[str, Any] | None:
    # 修复车 DI-1 写口过滤:非 A 股形代码拒写(不落库不扇出),warning 留痕
    ts_code = str(row.get("ts_code") or "").strip().upper()
    if not _A_SHARE_TS_CODE.match(ts_code):
        logger.warning("insert_event_impact rejected non-A-share ts_code=%r event_id=%s", row.get("ts_code"), row.get("event_id"))
        return None
    payload = dict(row)
    payload["ts_code"] = ts_code  # 落库用归一形(strip+upper·与校验同一值)
    payload["market_validation"] = json.dumps(payload.get("market_validation") or {}, ensure_ascii=False, default=str)
    payload["metadata"] = json.dumps(payload.get("metadata") or {}, ensure_ascii=False, default=str)
    # P-10(修复车):ON CONFLICT DO NOTHING = 同轮重插的 DB 兜底(迁移 095 加 uq(event_id,ts_code)
    # 后真生效·首行即胜者·重插不再产第二行);刻意用无 target 形——带列 target 在约束缺位时
    # 运行期报错,无 target 形在「合并→Codex apply」窗口内不炸、apply 后即生效。
    # 冲突 → RETURNING 空 → inserted=None → 下方扇出门自然跳过(首行已扇出·不重复告警)。
    insert_sql = """
        INSERT INTO event_stock_impacts (
            event_id, ts_code, stock_name, impact_direction, impact_level,
            impact_path, mapping_confidence, final_confidence,
            market_validation, reasoning, risks, metadata,
            effective_time, created_at, updated_at
        )
        VALUES (
            CAST(:event_id AS VARCHAR(120)), :ts_code, :stock_name, :impact_direction, :impact_level,
            :impact_path, :mapping_confidence, :final_confidence,
            CAST(:market_validation AS jsonb), :reasoning, :risks,
            CAST(:metadata AS jsonb),
            COALESCE(
                (
                    SELECT event_time
                    FROM event_records
                    WHERE event_id = CAST(:event_id AS VARCHAR(120))
                ),
                now()
            ),
            now(), now()
        )
        ON CONFLICT DO NOTHING
        RETURNING id
    """
    if session is not None:
        inserted_row = session.execute(text(insert_sql), payload).mappings().one_or_none()
        inserted = dict(inserted_row) if inserted_row else None
    else:
        inserted = fetch_one_returning(insert_sql, payload)
    # C-0f ① EVENT_HIT 保 ACTIVE-only:PROPOSED mapping 的影子影响存在但不告警不扇出(shadow 命门)
    impact_meta = row.get("metadata") or {}
    mapping_status = str(impact_meta.get("mapping_status") or "")
    fanout_eligible = not (mapping_status and mapping_status != "ACTIVE")
    # C-3 洞二扇出门:hint-only(正文未命中·已降档 weak/secondary)仅当事件 severity 达标
    # (财报/重大政策白名单·caller 判定后随 metadata 携带)才扇出——hint-only-weak 落库不扇出
    if impact_meta.get("hint_only") and not impact_meta.get("severity_qualified"):
        fanout_eligible = False
    # B-3 EVENT_HIT:影响落库后扇出待办(best-effort·生产者失败不打挂事件落库)
    if fanout and fanout_eligible and inserted and inserted.get("id"):
        fanout_event_hit(row, impact_id=int(inserted["id"]))
    if inserted is None:
        return None
    return {**inserted, "_fanout_eligible": fanout_eligible}


def fanout_event_hit(row: dict[str, Any], *, impact_id: int) -> None:
    try:
        from src.services.action_queue_producers import produce_event_hits

        produce_event_hits(
            event_impact_id=int(impact_id),
            event_id=str(row.get("event_id") or ""),
            ts_code=str(row.get("ts_code") or ""),
            impact_level=row.get("impact_level"),
            stock_name=row.get("stock_name"),
        )
    except Exception:  # noqa: BLE001
        logger.warning("EVENT_HIT fanout failed impact_id=%s", impact_id, exc_info=True)


def normalize_event_ids(event_ids: Iterable[Any] | str | None) -> list[str]:
    if event_ids is None:
        return []
    if isinstance(event_ids, str):
        values: Iterable[Any] = (event_ids,)
    elif isinstance(event_ids, Iterable):
        values = event_ids
    else:
        return []
    normalized: list[str] = []
    seen: set[str] = set()
    for value in values:
        if not isinstance(value, str):
            continue
        event_id = value.strip()
        if not event_id or len(event_id) > 120 or "\x00" in event_id or event_id in seen:
            continue
        seen.add(event_id)
        normalized.append(event_id)
    return normalized


def list_recent_event_impacts_for_report(
    *,
    event_ids: Iterable[Any] | str | None = None,
    limit: int = 30,
) -> list[dict[str, Any]]:
    normalized_ids = normalize_event_ids(event_ids)
    bounded_limit = min(max(int(limit), 0), 30)
    if not normalized_ids or bounded_limit == 0:
        return []
    return fetch_all(
        """
        SELECT e.event_title, e.event_type, e.polarity, i.ts_code, i.stock_name,
               i.impact_level, i.final_confidence, i.impact_path, i.risks
        FROM event_stock_impacts i
        JOIN event_records e ON e.event_id = i.event_id
        WHERE i.event_id = ANY(:event_ids)
          AND (i.metadata->>'mapping_status') IS DISTINCT FROM 'PROPOSED'  -- C-0f ① 泄露堵(用户报告)
        ORDER BY i.id DESC
        LIMIT :limit
        """,
        {"event_ids": normalized_ids, "limit": bounded_limit},
    )
