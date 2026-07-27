"""C-1a 成员证据地基:evidence_refs 统一 schema + 一次性上调咬合框架(C 线唯一上调引擎·承重)。

- **一次性上调(①·纠正 evidence_floor)**:上调只在证据**首次挂载**时发生——幂等键=evidence ref
  (kind+ref_id·qa id / news_id);已在 evidence_refs 即 **no-op**;单次 `strength = max(current, tier)`,
  **不用每轮 GREATEST 重抬**(否则 C-2 后续衰减被 C-1 重跑抹掉·静态文本盖过市场·违背只降不升)。
  C-1 一次性抬升 → C-2 之后自由衰减;证据(结构事实)与 C-2(市场行为)正交、各写各的、无持久 floor。
- **DEMOTED(⑦·洞 2 显式禁止)**:只挂证据、不动 strength、不动 status——C-1 **不得顺带复活
  DEMOTED**(翻案走 C-2 增量·登 backlog);单测钉死。
- **evidence_refs 统一 schema(④·同 K-4 个股页证据 tab)**:
  `[{kind, ref_id, url, snippet, confidence_tier, observed_at}]`;C-0c 存量单 dict 形
  ({kind:'concept_board',...})读取时归一成 list、原样保留。
- **档位表(②·以 0.8/0.6 消费刻度为锚)**:互动易公司确认 0.8(最强·超 direct 阈)/公告正文提及
  driver 0.65/新闻共现**累积 ≥5 条独立新闻**才 0.6(单条不给档·档位由 C-1b 聚合后调本框架);
  **概念成分不作上调依据**(同源自我强化=图谱自我强化·仅登 evidence_refs·C-0c 已挂);研报 v1 缓行。
- 复用给 C-1b(新闻共现)/C-1c(公告)/C-1d(互动易):各源只负责「找到证据 → 调 upgrade」。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

from src.infrastructure.postgres import fetch_all, fetch_one_returning

logger = logging.getLogger(__name__)

# ② 档位常量(kind → tier·键=ref.kind 契约枚举·C-1c 调研裁定改齐);概念成分刻意不在表内
# (不作上调依据·仅登 evidence_refs);investor_qa 为 C-1a 上线真相·不随契约草案 irm_qa 改名。
TIER_INVESTOR_QA = 0.8
TIER_IR_RECORD = 0.8  # 渠道 B:投资者关系活动记录表(深+北·LLM 确认·C-1c-ii)
TIER_ANNOUNCEMENT = 0.65
TIER_NEWS_COOCCURRENCE = 0.6
EVIDENCE_TIERS: dict[str, float] = {
    "investor_qa": TIER_INVESTOR_QA,
    "ir_record": TIER_IR_RECORD,
    "announcement_mention": TIER_ANNOUNCEMENT,
    "news_cooccur": TIER_NEWS_COOCCURRENCE,
}
NEWS_COOCCURRENCE_MIN_COUNT = 5  # ② 新闻共现累积门槛(按 (news_id,ts_code) 去重·C-1b 用)

EVIDENCE_REF_KEYS = ("kind", "ref_id", "url", "snippet", "confidence_tier", "observed_at")  # ④ schema 定稿


def make_evidence_ref(
    *,
    kind: str,
    ref_id: str,
    url: str | None = None,
    snippet: str | None = None,
    confidence_tier: float | None = None,
    observed_at: str | None = None,
) -> dict[str, Any]:
    """④ schema 构造器:kind/ref_id 必填(幂等键)·键集恒等于 schema 定稿(不多不少)。"""
    if not str(kind or "").strip() or not str(ref_id or "").strip():
        raise ValueError("evidence ref 必须带 kind + ref_id(幂等键)")
    return {
        "kind": str(kind).strip(),
        "ref_id": str(ref_id).strip(),
        "url": url,
        "snippet": snippet,
        "confidence_tier": confidence_tier,
        "observed_at": observed_at or datetime.now().isoformat(timespec="seconds"),
    }


def normalize_evidence_refs(value: Any) -> list[dict[str, Any]]:
    """evidence_refs 列 → list 形(schema ④):C-0c 存量单 dict 包一层;json 字符串解开;非法落空。"""
    parsed = value
    if isinstance(parsed, str) and parsed:
        try:
            parsed = json.loads(parsed)
        except (TypeError, ValueError):
            return []
    if isinstance(parsed, dict):
        return [parsed]  # C-0c 存量形({kind:'concept_board',...})·原样保留进列表
    if isinstance(parsed, list):
        return [item for item in parsed if isinstance(item, dict)]
    return []


def has_evidence_ref(refs: list[dict[str, Any]], kind: str, ref_id: str) -> bool:
    return any(
        str(item.get("kind") or "") == str(kind) and str(item.get("ref_id") or "") == str(ref_id)
        for item in refs
    )


def apply_evidence_upgrade(
    row: dict[str, Any],
    evidence_ref: dict[str, Any],
    tier: float,
) -> dict[str, Any]:
    """① 一次性上调(纯函数):返回 {action, refs, strength}。

    action ∈ noop(幂等键已存·全 no-op) / attached(只挂证据·DEMOTED 或 tier≤current) / upgraded。
    命门:重跑同 ref = noop——C-1 抬 0.8 → C-2 衰到 0.64 → C-1 重跑**不重抬**(非每轮 GREATEST)。
    """
    ref = dict(evidence_ref)
    if not str(ref.get("kind") or "").strip() or not str(ref.get("ref_id") or "").strip():
        raise ValueError("evidence ref 必须带 kind + ref_id(幂等键)")
    if ref.get("confidence_tier") is None:
        ref["confidence_tier"] = float(tier)
    refs = normalize_evidence_refs(row.get("evidence_refs"))
    current = float(row.get("relation_strength") or 0.5)
    if has_evidence_ref(refs, str(ref["kind"]), str(ref["ref_id"])):
        return {"action": "noop", "refs": refs, "strength": current}
    new_refs = refs + [ref]
    status = str(row.get("status") or "")
    if status == "DEMOTED":
        # ⑦ 洞 2(显式禁止):DEMOTED 只挂证据·不动 strength·不动 status(翻案权在 C-2·不得顺带复活)
        return {"action": "attached", "refs": new_refs, "strength": current}
    new_strength = max(current, float(tier))
    action = "upgraded" if new_strength > current else "attached"
    return {"action": action, "refs": new_refs, "strength": new_strength}


# MP-1(修复车·2026-07-10):单语句原子挂载——原「读改写跨两事务 + 整数组覆盖写回」在
# C-1d 异步 task × 21:00-22:00 内联扫重叠窗口下 lost-update(并发挂的 QA/IR ref 被稿值覆盖
# 即**永久丢**·CONFIRMED 不重跑)。化法:`||` 只增量拼接本 ref(不整组覆盖)、`@>` 按
# (kind, ref_id) 幂等门(已挂 → 0 行·不重挂不重抬)、GREATEST 按**写时活值**抬强度
# (并发 C-2 衰减不被读时稿值抹掉);DEMOTED 分支并入 CASE(strength 原值·只挂证据)。
# 存量单 dict 形 evidence_refs(schema ④)由 jsonb_build_array 包住保留、不丢。
_ATOMIC_EVIDENCE_UPGRADE_SQL = """
    -- 写口意图[a_share_mappings:evidence-原子挂载+条件抬强度]·单语句(MP-1)·时钟:**不 bump updated_at**(不扰 C-0f 时钟)
    UPDATE a_share_mappings
    SET evidence_refs = CASE
            WHEN evidence_refs IS NULL THEN CAST('[]' AS jsonb)
            WHEN jsonb_typeof(evidence_refs) = 'array' THEN evidence_refs
            WHEN jsonb_typeof(evidence_refs) = 'object' THEN jsonb_build_array(evidence_refs)
            ELSE CAST('[]' AS jsonb)
        END || CAST(:ref_element AS jsonb),
        relation_strength = CASE
            WHEN status = 'DEMOTED' THEN relation_strength
            ELSE GREATEST(COALESCE(relation_strength, 0.5), CAST(:tier AS double precision))
        END
    WHERE id = :id
      AND NOT (COALESCE(evidence_refs, CAST('[]' AS jsonb)) @> CAST(:ref_key AS jsonb))
    RETURNING relation_strength
"""


def upgrade_relation_strength(mapping_id: str, evidence_ref: dict[str, Any], tier: float) -> dict[str, Any]:
    """一次性上调入口(DB):C-1b/c/d 各源统一调这里(C 线唯一上调通道)。

    - noop:不发 UPDATE(幂等·重跑零写;读-写窗口内并发已挂同 ref → 原子门 0 行·同报 noop);
    - attached:只挂 evidence_refs(DEMOTED / tier 不高于 current);
    - upgraded:挂 refs + 抬 strength(MP-1 后单语句原子完成·见 _ATOMIC_EVIDENCE_UPGRADE_SQL)。
    不 bump updated_at——那是 C-0f 归档时钟(A 90 天/B 180 天),证据挂载时间在 ref.observed_at 里。
    """
    rows = fetch_all(
        # tenant-ok: 全局图谱(C-1 上调引擎·非 user-scoped)。预读=missing 判别 + noop 快路径 +
        # action 预判(报告口径);写入真相在原子语句(预读稿值不进写)。
        "SELECT id, relation_strength, status, evidence_refs FROM a_share_mappings WHERE id = :id",
        {"id": str(mapping_id)},
    )
    if not rows:
        return {"ok": False, "action": "missing", "reason": f"mapping 不存在: {mapping_id}"}
    row = rows[0]
    outcome = apply_evidence_upgrade(row, evidence_ref, tier)
    if outcome["action"] == "noop":
        return {"ok": True, "action": "noop", "strength": outcome["strength"]}
    ref = outcome["refs"][-1]  # apply_evidence_upgrade 已补 confidence_tier 的 enriched ref
    updated = fetch_one_returning(
        _ATOMIC_EVIDENCE_UPGRADE_SQL,
        {
            "id": str(mapping_id),
            "ref_element": json.dumps([ref], ensure_ascii=False),
            "ref_key": json.dumps(
                [{"kind": str(ref["kind"]), "ref_id": str(ref["ref_id"])}], ensure_ascii=False
            ),
            "tier": float(tier),
        },
    )
    if updated is None:
        # 读-判窗口内并发已挂同 ref → 原子门拦下(不重挂不重抬)=幂等 noop
        return {"ok": True, "action": "noop", "strength": outcome["strength"]}
    final_strength = float(updated.get("relation_strength") or 0.5)
    return {"ok": True, "action": outcome["action"], "strength": final_strength}
