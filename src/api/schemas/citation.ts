import { z } from "zod";

/** 引用(契约 Part B citation,全 nullish:后端字段不齐时降级保留可解析项)。 */
const strOrNum = z.union([z.string(), z.number()]);

export const citationSchema = z.object({
  id: strOrNum.nullish(),
  object_asset_id: strOrNum.nullish(),
  audit_id: strOrNum.nullish(),
  news_id: z.number().nullish(),
  raw_news_id: z.number().nullish(),
  confidence: z.number().nullish(),
  similarity_score: z.number().nullish(),
  kind: z.string().nullish(),
  type: z.string().nullish(),
  source: z.string().nullish(),
  source_type: z.string().nullish(),
  provider: z.string().nullish(),
  title: z.string().nullish(),
  name: z.string().nullish(),
  source_role: z.string().nullish(),
  url: z.string().nullish(),
  time: z.string().nullish(),
  timestamp: z.string().nullish(),
  created_at: z.string().nullish(),
  published_at: z.string().nullish(),
  date: z.string().nullish(),
  detail: z.string().nullish(),
  summary: z.string().nullish(),
  section: z.string().nullish(),
});

export type Citation = z.infer<typeof citationSchema>;

/** 引用的人话标题 + 来源(给 CitationChip 渲染,禁渲染原始端点)。 */
export function citationLabel(c: Citation): string {
  return c.title ?? c.name ?? c.summary ?? c.source ?? c.kind ?? c.type ?? "引用";
}
