"""C-1b 新闻共现证据(B 型·无迁移·复用 C-1a 一次性上调框架·最轻证据源)。

- **链(①·唯一直接链)**:news → event_source_links(news_id) → event_records.affected_topics
  `@>` topic(detect_topics 打标;C-0f 破环后含 PROPOSED topic → 影子映射也能算共现)。
- **强链过滤(②·必 ≥ 非 >)**:`confidence >= 0.82`(0.82 是真实档边界·吃 provider 0.98/related 0.95/
  targeted 0.92/唯一名 0.85/text_code+LLM 0.82;排 0.72 裸码 + 0.55 歧义弱链)。
- **roundup 守卫(②·命门·堵综述穿透)**:综述降档(单文>8票)让 0.98/0.95 落 0.85 仍过阈——
  「XX 板块大涨二十票」这类概念成分生成的盘面综述当共现 = 换通道重演图谱自我强化
  (概念成分已裁零上调);全通道 metadata.roundup=true(pg_writer)·一行谓词挡住最大噪声源。
- **全时段累积(③)**:题材/产业链是结构关系·历史共现仍是证据·按 news_id DISTINCT 去重·不滚动清零。
- **一次性上调(④·复用 C-1a)**:≥5 条独立新闻首次达成 → upgrade_relation_strength(tier 固定 0.6
  不随 count 缩放);ref_id=`cooccur:{ts_code}` per-mapping 稳定 marker → 后续新闻不重触发(noop)。
  **marker 反向面(已批)**:日后调参/重算掉到 <5 也不撤——文本证据不撤回·撤回权归 C-2 市场验证。
- **扫描范围(⑤)**:非 DEMOTED(PROPOSED shadow + ACTIVE);**DEMOTED 连证据都不挂(批准例外)**——
  共现可随时从源表(news_stock_links+event_records)重算·跳过无不可逆损失(与互动易/公告翻页流失
  本质不同);未来 C-2 翻案增量落地时,DEMOTED 行共现须现算、不得假设 marker 存在。
- **topic 改名漂移(①注记·已批)**:C-0c rename 不回写历史 affected_topics → 改名后共现按新名起算、
  旧名历史丢;可接受(改判量少·共现可重算)·一季后「某 topic 共现偏低」非 bug。
- 调度:周级 job(周六 22:00·C-2 周日 20:00 前);轻查询内联。
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from src.infrastructure.postgres import fetch_all
from src.services.news.theme_auto_propose_service import MARKET_NOISE_SOURCES
from src.services.ops.mapping_evidence_service import (
    NEWS_COOCCURRENCE_MIN_COUNT,
    TIER_NEWS_COOCCURRENCE,
    has_evidence_ref,
    normalize_evidence_refs,
    upgrade_relation_strength,
)

logger = logging.getLogger(__name__)

COOCCUR_KIND = "news_cooccur"
_TOP_NEWS_LIMIT = 5  # ④ ref 带 top_news_ids(抽审不用重跑计数)
_SNIPPET_TITLES = 3


def _cooccurrence_count(topic: str, ts_code: str) -> dict[str, Any]:
    """① 共现计数:per (topic, ts_code)·全时段·news_id DISTINCT 去重·强链 + roundup 双守卫。"""
    rows = fetch_all(
        # tenant-ok: 全局新闻/事件链聚合(非 user-scoped)。
        # affected_topics 谓词抄 mapping_validation_service.py:66 惯例(? 元素存在算子·已过 C-2
        # 真库 gate·无多态坑不需 CAST·扁平字符串数组下与 @> 等价——同列不养两套 idiom);
        # confidence >= 0.82 必 ≥ 非 >(0.82=text_code/LLM 确认真实档边界)。
        """
        SELECT COUNT(DISTINCT nsl.news_id) AS n,
               (ARRAY_AGG(DISTINCT nsl.news_id ORDER BY nsl.news_id DESC))[1:5] AS top_news_ids
        FROM news_stock_links nsl
          JOIN news_articles a ON a.id = nsl.news_id
          JOIN event_source_links esl ON esl.news_id = nsl.news_id
          JOIN event_records er ON er.event_id = esl.event_id
        WHERE nsl.ts_code = :ts_code
          AND er.affected_topics ? :topic
          AND nsl.confidence >= 0.82
          AND (nsl.metadata->>'roundup') IS DISTINCT FROM 'true'
          AND NOT (COALESCE(a.source, '') = ANY(:noise_sources))
        """,
        # 排热榜/资金流源(EVIDENCE-COOCCUR-HOTLIST·裁定包 2026-07-09):行情播报被 A-1 链上
        # 个股就计共现=热度当证据;清单与 K-5/C-4 untagged 池同源(MARKET_NOISE_SOURCES)。
        {"ts_code": str(ts_code).upper(), "topic": str(topic), "noise_sources": list(MARKET_NOISE_SOURCES)},
    )
    row = rows[0] if rows else {}
    top_ids = [int(x) for x in (row.get("top_news_ids") or []) if x is not None]
    return {"n": int(row.get("n") or 0), "top_news_ids": top_ids[:_TOP_NEWS_LIMIT]}


def _snippet_for(news_ids: list[int]) -> str | None:
    """④ snippet 引 top-N 共现新闻标题(强制引用·plan 251);查失败不阻断挂载(诚实降级为空)。"""
    if not news_ids:
        return None
    try:
        rows = fetch_all(
            # tenant-ok: 新闻标题引用(全局表)。
            "SELECT id, title FROM news_articles WHERE id = ANY(:ids) ORDER BY id DESC",
            {"ids": news_ids[:_SNIPPET_TITLES]},
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("cooccurrence snippet lookup failed: %s", exc)
        return None
    titles = [str(r.get("title") or "").strip() for r in rows if r.get("title")]
    return " / ".join(titles[:_SNIPPET_TITLES]) or None


def run_news_cooccurrence_scan() -> dict[str, Any]:
    """⑤ 周级扫描:非 DEMOTED 映射逐行数共现·≥5 且未挂 marker → 一次性 0.6(复用 C-1a 框架)。"""
    mappings = fetch_all(
        # tenant-ok: 全局图谱(⑤ 扫 PROPOSED shadow + ACTIVE;DEMOTED 连证据都不挂[批准例外:
        # 共现可随时重算·无不可逆损失]·ARCHIVED 退出影子链同跳过)。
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
        ref_id = f"cooccur:{ts_code}"
        # 性能:marker 先查内存 refs(行已带 evidence_refs)·已挂零 SQL(幂等重跑近零成本)
        if has_evidence_ref(normalize_evidence_refs(row.get("evidence_refs")), COOCCUR_KIND, ref_id):
            already_marked += 1
            continue
        try:
            count = _cooccurrence_count(topic, ts_code)
        except Exception as exc:  # noqa: BLE001 - 行级失败隔离(DE-FAB·不断轮)
            failed += 1
            logger.warning("cooccurrence count failed mapping=%s: %s", row.get("id"), exc)
            continue
        if count["n"] < NEWS_COOCCURRENCE_MIN_COUNT:
            below_threshold += 1  # <5 不挂(单条共现不作证据)
            continue
        ref = {
            "kind": COOCCUR_KIND,
            "ref_id": ref_id,
            "url": None,
            "snippet": _snippet_for(count["top_news_ids"]),
            "confidence_tier": TIER_NEWS_COOCCURRENCE,
            "observed_at": datetime.now().isoformat(timespec="seconds"),
            "n": count["n"],
            "top_news_ids": count["top_news_ids"],
        }
        out = upgrade_relation_strength(str(row["id"]), ref, TIER_NEWS_COOCCURRENCE)
        if not out.get("ok"):
            failed += 1
        elif out.get("action") == "upgraded":
            upgraded += 1
        elif out.get("action") in ("attached", "noop"):
            attached += 1
    result = {
        "scanned": scanned,
        "already_marked": already_marked,  # ④ marker 幂等(后续新闻不重触发·调参掉 <5 也不撤)
        "below_threshold": below_threshold,
        "upgraded": upgraded,
        "attached": attached,
        "failed": failed,
        "degraded": failed > 0,
    }
    logger.info("news cooccurrence scan: %s", result)
    return result
