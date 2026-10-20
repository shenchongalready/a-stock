"""C-1c-i 公告提及证据(A 型·纯逻辑·无迁移·复用 C-1a 框架·结构仿 C-1b)。

- **链 A(裁定·唯一打标口径复用)**:announcement_insights.news_id → event_source_links →
  event_records.affected_topics ? topic;ts_code 直接用 insights 列(公告解析链已带·不经
  news_stock_links)。affected_topics 打标只用 news 表面文本(不含 PDF 正文)——正文提及但
  标题/摘要不提的公告会 miss(覆盖损失·非正确性损失·链 B[insights 文本直配]登 backlog)。
- **挂载(裁定·per-mapping 单 marker·同 C-1b 结构)**:≥1 条合格公告 → 一枚 marker
  `ann:{ts_code}` 挂 0.65(kind='announcement_mention');首挂后 noop(has_evidence_ref 内存预跳);
  ref 带 n/top_news_ids + url:=首条 insights.metrics.pdf_url + snippet:=首条
  metrics.evidence_snippets(引用来自 PDF 正文抽取·查失败诚实置空不阻断·DE-FAB)。
- **DEMOTED 走框架默认(只挂证据不动 strength·禁复活)**——无需 C-1b 式跳过特例(公告 insights
  已落库可重算·但挂了也无害·撤回权归 C-2);扫描范围同 C-1b 取 PROPOSED+ACTIVE
  (ARCHIVED 退出影子链不挂)。
- 调度:周级内联 job·周六 21:00(C-0b 20:00 后·C-1b 22:00 前·周日 C-2/C-0f 前)。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

from src.infrastructure.postgres import fetch_all
from src.services.ops.mapping_evidence_service import (
    TIER_ANNOUNCEMENT,
    has_evidence_ref,
    normalize_evidence_refs,
    upgrade_relation_strength,
)

logger = logging.getLogger(__name__)

ANNOUNCEMENT_KIND = "announcement_mention"
ANNOUNCEMENT_MIN_COUNT = 1  # ≥1 条合格公告即挂(单条公告正文提及已是确认性证据·区别于共现 ≥5)


def _announcement_count(topic: str, ts_code: str) -> dict[str, Any]:
    """链 A:per (topic, ts_code) 数合格公告(news_id 去重)·同查带出 top 5(抽审不用重跑)。"""
    rows = fetch_all(
        # tenant-ok: 全局公告/事件链聚合(非 user-scoped)。
        # affected_topics 谓词沿 mapping_validation_service.py:66 / C-1b 惯例(? 算子·同列单一 idiom)。
        """
        SELECT COUNT(DISTINCT ai.news_id) AS n,
               (ARRAY_AGG(DISTINCT ai.news_id ORDER BY ai.news_id DESC))[1:5] AS top_news_ids
        FROM announcement_insights ai
          JOIN event_source_links esl ON esl.news_id = ai.news_id
          JOIN event_records er ON er.event_id = esl.event_id
        WHERE ai.ts_code = :ts_code
          AND er.affected_topics ? :topic
          AND (ai.metrics->>'value_tier') IS DISTINCT FROM 'low'
          AND (ai.metrics->>'parse_status') IS DISTINCT FROM 'metadata_only'
          AND jsonb_array_length(COALESCE(ai.metrics->'evidence_snippets', '[]'::jsonb)) > 0
        """,
        # 实质提及三谓词(EVIDENCE-ANN-SUBSTANTIVE·裁定包 2026-07-09):跳低价值档/仅元数据解析;
        # 「实质 topic 提及」的机器可判形 = PDF 正文真抽到 evidence_snippets(空=只有标题级关联·不算确认)。
        {"ts_code": str(ts_code).upper(), "topic": str(topic)},
    )
    row = rows[0] if rows else {}
    top_ids = [int(x) for x in (row.get("top_news_ids") or []) if x is not None]
    return {"n": int(row.get("n") or 0), "top_news_ids": top_ids}


def _first_insight_payload(news_ids: list[int]) -> tuple[str | None, str | None]:
    """首条(最近 news_id)insights.metrics → (pdf_url, evidence_snippets 首条);查失败诚实置空。"""
    if not news_ids:
        return None, None
    try:
        rows = fetch_all(
            # tenant-ok: 公告 insights 引用(全局表)。
            "SELECT news_id, metrics FROM announcement_insights WHERE news_id = :news_id LIMIT 1",
            {"news_id": int(news_ids[0])},
        )
    except Exception as exc:  # noqa: BLE001 - DE-FAB:引用查询失败不阻断挂载
        logger.warning("announcement evidence payload lookup failed news_id=%s: %s", news_ids[0], exc)
        return None, None
    metrics = (rows[0] if rows else {}).get("metrics")
    if isinstance(metrics, str):
        try:
            metrics = json.loads(metrics)
        except (TypeError, ValueError):
            metrics = {}
    if not isinstance(metrics, dict):
        metrics = {}
    url = metrics.get("pdf_url") or None
    snippets = metrics.get("evidence_snippets")
    snippet = str(snippets[0]) if isinstance(snippets, list) and snippets else None
    return url, snippet


def run_announcement_evidence_scan() -> dict[str, Any]:
    """周级扫描:非 DEMOTED 映射(PROPOSED shadow + ACTIVE)·≥1 合格公告且未挂 marker → 一次性 0.65。"""
    mappings = fetch_all(
        # tenant-ok: 全局图谱(扫 PROPOSED shadow + ACTIVE;DEMOTED 不扫[挂了也只挂不动·省查询]·
        # ARCHIVED 退出影子链同排除·同 C-1b 口径)。
        """
        SELECT id, topic, ts_code, evidence_refs
        FROM a_share_mappings
        WHERE status IN ('PROPOSED', 'ACTIVE')
        ORDER BY id
        """,
        {},
    )
    scanned = 0
    already_marked = 0
    below_threshold = 0
    upgraded = 0
    attached = 0
    failed = 0
    for row in mappings:
        ts_code = str(row.get("ts_code") or "").upper()
        topic = str(row.get("topic") or "")
        if not ts_code or not topic:
            continue
        scanned += 1
        ref_id = f"ann:{ts_code}"
        # 幂等:marker 内存预跳(行已带 evidence_refs·已挂零 SQL·同 C-1b)
        if has_evidence_ref(normalize_evidence_refs(row.get("evidence_refs")), ANNOUNCEMENT_KIND, ref_id):
            already_marked += 1
            continue
        try:
            count = _announcement_count(topic, ts_code)
        except Exception as exc:  # noqa: BLE001 - 行级失败隔离(DE-FAB·不断轮)
            failed += 1
            logger.warning("announcement count failed mapping=%s: %s", row.get("id"), exc)
            continue
        if count["n"] < ANNOUNCEMENT_MIN_COUNT:
            below_threshold += 1
            continue
        url, snippet = _first_insight_payload(count["top_news_ids"])
        ref = {
            "kind": ANNOUNCEMENT_KIND,
            "ref_id": ref_id,
            "url": url,  # 首条 metrics.pdf_url(查失败 null·不阻断)
            "snippet": snippet,  # 首条 metrics.evidence_snippets(PDF 正文抽取·强制引用)
            "confidence_tier": TIER_ANNOUNCEMENT,
            "observed_at": datetime.now().isoformat(timespec="seconds"),
            "n": count["n"],
            "top_news_ids": count["top_news_ids"],
        }
        out = upgrade_relation_strength(str(row["id"]), ref, TIER_ANNOUNCEMENT)
        if not out.get("ok"):
            failed += 1
        elif out.get("action") == "upgraded":
            upgraded += 1
        elif out.get("action") in ("attached", "noop"):
            attached += 1
    result = {
        "scanned": scanned,
        "already_marked": already_marked,
        "below_threshold": below_threshold,
        "upgraded": upgraded,
        "attached": attached,
        "failed": failed,
        "degraded": failed > 0,
    }
    logger.info("announcement evidence scan: %s", result)
    return result
