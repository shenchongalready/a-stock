import { z } from "zod";

/**
 * K-4 映射可见性(`GET /analytics/stocks/{ts_code}/chain-mappings`,shape 照 `docs/backend/CONTRACT-FINAL.md` K-4 段):
 * - `validation_stats` 为投影(sample_n←n / hit_ratio←consistency / t_stat←t;主 T+1 缺则 T+3 fallback,
 *   `horizon` 标实际窗口——**前端必须据此标注,防语义漂移**;全缺=null 无 horizon)。
 * - `evidence_refs.kind` 实现真相五枚举(FE-HANDOFF-040 补第五值):investor_qa(0.8)/ir_record(0.8)/
 *   announcement_mention(0.65)/news_cooccur(0.6)/corporate_action_successor(并购继承·档见实现)。
 *   kind 校验保持 `z.string().nullish()` 非严格枚举——新值到来不炸 parse,中文化在 EVIDENCE_KIND_LABEL。
 * - 仅 status='ACTIVE' 可见(后端硬过滤·C-0f 泄露红线);消费档 relation_strength ≥0.8 direct / ≥0.6 secondary。
 */
const num = z.coerce.number().finite().nullable().optional();

export const mappingValidationStatsSchema = z
  .object({
    sample_n: num,
    hit_ratio: num,
    t_stat: num,
    horizon: z.string().nullish(), // "T+1" | "T+3"(投影实际取的窗口)
  })
  .passthrough();

export const evidenceRefSchema = z
  .object({
    kind: z.string().nullish(),
    ref_id: z.union([z.string(), z.number()]).nullish(),
    title: z.string().nullish(),
    url: z.string().nullish(),
    snippet: z.string().nullish(),
    confidence_tier: num,
    observed_at: z.string().nullish(),
  })
  .passthrough();
export type EvidenceRef = z.infer<typeof evidenceRefSchema>;

export const chainMappingItemSchema = z
  .object({
    mapping_id: z.union([z.string(), z.number()]).nullish(),
    topic: z.string().nullish(),
    node: z.string().nullish(),
    relation_type: z.string().nullish(),
    relation_strength: num,
    status: z.string().nullish(),
    validation_stats: mappingValidationStatsSchema.nullish(),
    evidence_refs: z.array(evidenceRefSchema).default([]),
  })
  .passthrough();
export type ChainMappingItem = z.infer<typeof chainMappingItemSchema>;

export const stockChainMappingsSchema = z.object({ items: z.array(chainMappingItemSchema).default([]) }).passthrough();
export type StockChainMappings = z.infer<typeof stockChainMappingsSchema>;
