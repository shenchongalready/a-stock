import { z } from "zod";

/**
 * FE-HANDOFF-037(K-5 行级强度档):`matched_stocks` **恒为数组**——无链=空数组(非 null/非缺字段)→
 * `.array()` 非 optional。注意:主 `?ts_code=X` 路径只含 X 的链、缺口三路径 show-all——
 * 消费端一律按当前 ts_code 过滤,别假设穷尽或跨路径一致。
 */
export const matchedStockSchema = z
  .object({
    ts_code: z.string(),
    // FE-HANDOFF-040:后端保证五键全非空、name 三级兜底(ETF name=ts_code);前端仍留 nullish
    // 容错保承重(严格 string 一旦后端回归返 null → 整 newsRow parse 失败 → 新闻列表整段掉),
    // 渲染侧兜底 name ?? ts_code(TargetedNews.tsx)。架构师裁定:保持不收紧。
    name: z.string().nullish(),
    relation_type: z.string().nullish(),
    match_method: z.string().nullish(),
    confidence: z.coerce.number().finite().nullish(),
  })
  .passthrough();
export type MatchedStock = z.infer<typeof matchedStockSchema>;

/** 新闻(/news → NewsRow[]、/news/holdings)。字段对齐真后端(FE-HANDOFF-029/037)。 */
export const newsRowSchema = z
  .object({
    id: z.union([z.number(), z.string()]).nullish(),
    title: z.string(),
    summary: z.string().nullish(),
    source: z.string().nullish(),
    url: z.string().nullish(),
    published_at: z.string().nullish(),
    created_at: z.string().nullish(),
    sentiment: z.string().nullish(),
    // 批5 Codex 核:/news 有 matched_ts_codes[](关联代码 chips)+ related_industries + themes。
    matched_ts_codes: z.array(z.string()).default([]),
    matched_stocks: z.array(matchedStockSchema).default([]),
    related_ts_codes: z.string().nullish(),
    // FE-BUG-NEWSIND(同 QA-N2 家族):真后端该字段存在逗号串形("PVDF概念,氟化工概念"),
    // 旧纯数组 schema 使整行 parse 失败 → unwrapList 跳行(真核:12 条新闻掉)。union 容两形,串按半/全角逗号切分。
    related_industries: z
      .union([z.array(z.string()), z.string()])
      .nullish()
      .transform((v) => (typeof v === "string" ? v.split(/[,，]/).map((s) => s.trim()).filter(Boolean) : v)),
    themes: z.array(z.string()).nullish(),
  })
  .passthrough();
export type NewsRow = z.infer<typeof newsRowSchema>;

/** /news/holdings:matched_ts_codes[] + related_ts_codes:str(非 ts_codes)+ news[]。 */
export const holdingsNewsSchema = z
  .object({
    matched_ts_codes: z.array(z.string()).default([]),
    related_ts_codes: z.string().nullish(),
    news: z.array(newsRowSchema).default([]),
  })
  .passthrough();
export type HoldingsNews = z.infer<typeof holdingsNewsSchema>;
