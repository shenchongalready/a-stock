"""A 股产业链映射 · C-0a 存储反转后唯一真相在 DB(mapping_topics + a_share_mappings·迁移 086)。

- **唯一读取入口 get_mapping_snapshot()(BE-T2)**:读 mapping_topics + a_share_mappings[status='ACTIVE']
  拼回原 yaml dict 形状(进程内缓存+TTL);detect_topics / event_extractor 全喝这口井。
- load_mapping()/MAPPING_PATH 已删(backlog 清理 2026-07-09):data/ashare_mapping.yaml 仅存作迁移
  086 的迁入源归档(086 缺 yaml 显式 raise·fresh 重放需要),运行态零消费。
- sync_mappings_to_db 已删(C-0a ⑤):yaml→DB 迁入由 086 一次性完成;保留可写路径=双真相僵尸。
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any

from sqlalchemy import text

from src.infrastructure.postgres import session_scope

logger = logging.getLogger(__name__)

SNAPSHOT_TTL_SECONDS = 300  # mapping 低频变更(周级验证/人工),TTL 内陈旧可接受;写方无需主动失效


# 竞态良性:并发首建最多重复构建一次,dict 整体替换无脏读(CPython 赋值原子)
# C-0f ①:双档缓存——False=消费档(仅 ACTIVE·默认) / True=打标档(ACTIVE∪PROPOSED·影子链)
_snapshot_cache: dict[bool, dict[str, Any]] = {
    False: {"at": 0.0, "data": None},
    True: {"at": 0.0, "data": None},
}


def invalidate_mapping_snapshot_cache() -> None:
    for slot in _snapshot_cache.values():
        slot["data"] = None
        slot["at"] = 0.0


def get_mapping_snapshot(*, include_proposed: bool = False, force_refresh: bool = False) -> dict[str, Any]:
    """唯一读取入口(BE-T2·C-0a):mapping_topics + a_share_mappings 拼回原 yaml dict 形状。

    C-0f ① 破环:include_proposed=False(默认·消费档·仅 ACTIVE·不破现有);
    True=打标档(ACTIVE∪PROPOSED·detect_topics/event_extractor 用·PROPOSED 进验证链攒 C-2 样本,
    对用户不可见——用户读点过滤见 event_stock_impacts 各口)。
    形状契约(钉死·detect_topics/event_extractor 消费,变形=事件抽取静默走样):
      {topic: {"description": str, "global_drivers": [str],
               "nodes": {node: [{"ts_code", "name", "relation_type", "evidence", ...}]}}}
    ——item 的 "name" 由列 stock_name 映射(yaml 键是 name);多余键(sector_hints /
    relation_strength)消费侧按键取值、自动忽略。进程内缓存 + TTL(双档独立)。
    """
    now = time.monotonic()
    slot = _snapshot_cache[bool(include_proposed)]
    if not force_refresh and slot["data"] is not None and now - slot["at"] < SNAPSHOT_TTL_SECONDS:
        return slot["data"]
    data = _build_mapping_snapshot(include_proposed=include_proposed)
    slot["data"] = data
    slot["at"] = now
    return data


def _build_mapping_snapshot(*, include_proposed: bool = False) -> dict[str, Any]:
    # 两档均为写死字面量(非拼接外部输入·sql_identifiers 纪律无涉)
    status_filter = "status IN ('ACTIVE', 'PROPOSED')" if include_proposed else "status = 'ACTIVE'"
    allowed_statuses = {"ACTIVE", "PROPOSED"} if include_proposed else {"ACTIVE"}
    with session_scope() as session:
        topic_rows = (
            session.execute(
                # tenant-ok: 全局图谱(非 user-scoped)
                text("SELECT topic, description, global_drivers, sector_hints, status FROM mapping_topics")
            )
            .mappings()
            .all()
        )
        member_rows = (
            session.execute(
                text(
                    f"""
                    SELECT topic, industry_chain_node, ts_code, stock_name,
                           relation_type, relation_strength, evidence
                    FROM a_share_mappings
                    WHERE {status_filter}
                    ORDER BY topic, industry_chain_node, id
                    """
                )
            )
            .mappings()
            .all()
        )
    topic_status = {str(r["topic"]): str(r["status"] or "ACTIVE") for r in topic_rows}
    snapshot: dict[str, Any] = {}
    for row in topic_rows:
        if str(row["status"] or "ACTIVE") not in allowed_statuses:
            continue  # 档外 topic 整体退出快照(其成员随之不挂·不复活)
        snapshot[str(row["topic"])] = {
            "description": str(row["description"] or ""),
            "global_drivers": [str(x) for x in _as_list(row["global_drivers"])],
            "sector_hints": [str(x) for x in _as_list(row["sector_hints"])],  # 契约外多余键(hint→topic 对照)
            "nodes": {},
        }
    for row in member_rows:
        topic = str(row["topic"])
        entry = snapshot.get(topic)
        if entry is None:
            if topic in topic_status:
                continue  # topic 行存在但非 ACTIVE → 成员不挂
            # topic 行缺失=数据缺口:不静默丢成员,裸条目兜底 + 告警(DE-FAB)
            logger.warning("a_share_mappings 成员 topic=%s 在 mapping_topics 无行——裸条目兜底(核查 086 迁入)", topic)
            entry = snapshot.setdefault(topic, {"description": "", "global_drivers": [], "sector_hints": [], "nodes": {}})
        strength = row["relation_strength"]
        entry["nodes"].setdefault(str(row["industry_chain_node"] or ""), []).append(
            {
                "ts_code": row["ts_code"],
                "name": row["stock_name"],  # 形状契约:yaml 键 name ← 列 stock_name
                "relation_type": row["relation_type"],
                "relation_strength": float(strength) if strength is not None else None,
                "evidence": row["evidence"],
            }
        )
    return snapshot


def _as_list(value: Any) -> list[Any]:
    """JSONB 经驱动可能回 list 或 json 字符串,统一成 list;非法值落空列表(不崩)。"""
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value:
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return []
        return parsed if isinstance(parsed, list) else []
    return []


def detect_topics(text: str, mapping: dict[str, Any] | None = None) -> list[str]:
    # C-0f ① 打标点:默认打标档(ACTIVE∪PROPOSED)——PROPOSED topic 进 affected_topics 走影子验证链
    mapping = mapping or get_mapping_snapshot(include_proposed=True)
    normalized = (text or "").lower()
    topics: list[str] = []
    for topic, cfg in mapping.items():
        drivers = [str(x) for x in (cfg.get("global_drivers") or [])]
        node_terms: list[str] = []
        for node, items in (cfg.get("nodes") or {}).items():
            node_terms.append(str(node))
            for item in items or []:
                node_terms.extend(
                    str(item.get(k) or "")
                    for k in ("ts_code", "name", "relation_type", "evidence")
                    if item.get(k)
                )
        needles = [topic, str(cfg.get("description") or "")] + drivers + node_terms
        if any(n and n.lower().replace("_", " ") in normalized for n in needles):
            topics.append(topic)
    return topics


def candidate_impacts_for_topics(topics: list[str], *, limit_per_topic: int = 20) -> list[dict[str, Any]]:
    if not topics:
        return []
    with session_scope() as session:
        rows = session.execute(
            # C-0f ① 影响创建层:PROPOSED 也生成 event_stock_impacts(→ ts_event_returns → C-2 样本·
            # 破鸡生蛋死结);用户不可见由 EVENT_HIT 扇出过滤 + 用户读点 mapping_status 过滤保证。
            # 唯一 caller = event_driven_news_workflow(创建影响);行内 status 随 SELECT * 带出供打标。
            text(
                """
            SELECT * FROM a_share_mappings
            WHERE topic = ANY(:topics)
              AND status IN ('ACTIVE', 'PROPOSED')
            ORDER BY topic, relation_strength DESC
            """
            ),
            {"topics": topics},
        ).mappings().all()
    counts: dict[str, int] = {}
    result: list[dict[str, Any]] = []
    for row in rows:
        topic = row["topic"]
        counts[topic] = counts.get(topic, 0)
        if counts[topic] >= limit_per_topic:
            continue
        counts[topic] += 1
        result.append(dict(row))
    return result


def _project_validation_stats(value: Any) -> dict[str, Any] | None:
    """K-4 投影:源 JSONB `{T+1:{n,t,consistency,verdict,...},T+3:{...}}` →
    `{sample_n, hit_ratio, t_stat, horizon}`——主 T+1、缺则 T+3 fallback、`horizon` 标实际
    窗口(裁定②·防静默 fallback 语义漂移);全缺 → None。insufficient 档 t 缺 → t_stat=None(诚实)。
    """
    parsed = value
    if isinstance(parsed, str) and parsed:
        try:
            parsed = json.loads(parsed)
        except (TypeError, ValueError):
            return None
    if not isinstance(parsed, dict):
        return None
    for horizon_key in ("T+1", "T+3"):
        stats = parsed.get(horizon_key)
        if isinstance(stats, dict) and stats:
            return {
                "sample_n": stats.get("n"),
                "hit_ratio": stats.get("consistency"),
                "t_stat": stats.get("t"),
                "horizon": horizon_key,
            }
    return None


def list_stock_chain_mappings(ts_code: str) -> list[dict[str, Any]]:
    """K-4 端点数据:该票在册产业链映射(**硬过滤 status='ACTIVE'**·C-0f 泄露红线——
    PROPOSED/DEMOTED/ARCHIVED 一律不出前端)→ 契约投影(CONTRACT-FINAL K-4)。"""
    from src.services.ops.mapping_evidence_service import normalize_evidence_refs

    with session_scope() as session:
        rows = session.execute(
            text(
                """
            SELECT id, topic, industry_chain_node, relation_type, relation_strength,
                   status, validation_stats, evidence_refs
            FROM a_share_mappings
            WHERE ts_code = :ts_code
              AND status = 'ACTIVE'
            ORDER BY COALESCE(relation_strength, 0) DESC, id ASC
            """
            ),
            {"ts_code": str(ts_code).upper()},
        ).mappings().all()
    return [
        {
            "mapping_id": row["id"],
            "topic": row["topic"],
            "node": row["industry_chain_node"],
            "relation_type": row["relation_type"],
            "relation_strength": float(row["relation_strength"]) if row["relation_strength"] is not None else None,
            "status": row["status"],
            "validation_stats": _project_validation_stats(row["validation_stats"]),
            "evidence_refs": normalize_evidence_refs(row["evidence_refs"]),
        }
        for row in rows
    ]


def serialize_topics(topics: list[str]) -> str:
    return json.dumps(topics, ensure_ascii=False)
