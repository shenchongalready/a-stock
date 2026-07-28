import type { Citation } from "@/api/schemas/citation";
import type { EvidenceRef } from "@/api/schemas/mapping";

/**
 * FE-5 K-4 映射呈现纯函数(可测):evidence_refs → CitationChip 投影 + relation_strength 消费档。
 * kind 五枚举中文化(CONTRACT-FINAL:55 实现真相·FE-HANDOFF-040 补 corporate_action_successor);
 * 未知 kind 显原文(不造语义)。
 */

export const EVIDENCE_KIND_LABEL: Record<string, string> = {
  investor_qa: "互动易确认",
  ir_record: "调研纪要确认",
  announcement_mention: "公告提及",
  news_cooccur: "新闻共现",
  corporate_action_successor: "并购继承",
};

/** evidence_ref → Citation(CitationChip 复用;title 优先、退 kind 中文 + snippet 进 summary/detail 供 title 提示)。 */
export function evidenceRefToCitation(ref: EvidenceRef): Citation {
  const kindLabel = ref.kind ? (EVIDENCE_KIND_LABEL[ref.kind] ?? ref.kind) : null;
  return {
    id: ref.ref_id ?? null,
    kind: ref.kind ?? null,
    title: ref.title ?? kindLabel,
    source: kindLabel,
    url: ref.url ?? null,
    summary: ref.snippet ?? null,
    confidence: ref.confidence_tier ?? null,
    time: ref.observed_at ?? null,
  } as Citation;
}

/** 消费档(CONTRACT-FINAL:≥0.8 direct / ≥0.6 secondary / 其余弱)。 */
export function strengthLevel(strength: number | null | undefined): { label: string; tone: "brand" | "info" | "neutral" } | null {
  if (strength == null) return null;
  if (strength >= 0.8) return { label: "直接", tone: "brand" };
  if (strength >= 0.6) return { label: "间接", tone: "info" };
  return { label: "弱关联", tone: "neutral" };
}
