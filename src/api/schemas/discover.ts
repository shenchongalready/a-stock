import { z } from "zod";

/** 发现域:智能选股(iwencai)/ 主题赛道 / 自选分组。容错推断,**待合批 CONTRACT-SYNC**(本页不 smoke)。 */
const num = z.coerce.number().finite().nullable().optional();

/** /iwencai/query:NL screener 结果(标的/PE/PEG/ROE/主力净流入/匹配)。 */
export const screenerResultSchema = z
  .object({
    ts_code: z.string().nullish(),
    name: z.string().nullish(),
    pe: num,
    peg: num,
    roe: num,
    main_net_inflow: num,
    pct_chg: num,
    match: num,
  })
  .passthrough();
export type ScreenerResult = z.infer<typeof screenerResultSchema>;

/** FE-HANDOFF-032:GET /iwencai/query?q= 返 `{query, items, status, error, ...}`(items 非 results;401→status:FAIL)。 */
export const screenerResponseSchema = z
  .object({
    query: z.string().nullish(),
    items: z.array(screenerResultSchema).default([]),
    conditions: z.array(z.string()).default([]),
    status: z.string().nullish(),
    error: z.string().nullish(),
    x_claw_configured: z.boolean().nullish(),
    // 批6:列由 columns 动态渲(字段藏 columns、有则渲)。
    columns: z.array(z.string()).default([]),
    fetched_at: z.string().nullish(),
  })
  .passthrough();
export type ScreenerResponse = z.infer<typeof screenerResponseSchema>;

/** /themes:批6 Codex 核 id/slug/name/kind/description/category/parent_id;FE-CONSUME-001 f(BE-013 ㉒):已加 member_count/avg_pct_chg。 */
export const themeMemberSchema = z
  .object({ id: z.union([z.number(), z.string()]).nullish(), theme_id: z.union([z.number(), z.string()]).nullish(), ts_code: z.string().nullish(), stock_name: z.string().nullish(), weight: num, source: z.string().nullish(), note: z.string().nullish() })
  .passthrough();
export type ThemeMember = z.infer<typeof themeMemberSchema>;
export const themeSchema = z
  .object({
    id: z.union([z.number(), z.string()]),
    slug: z.string().nullish(),
    name: z.string().nullish(),
    description: z.string().nullish(),
    category: z.string().nullish(),
    parent_id: z.union([z.number(), z.string()]).nullish(),
    kind: z.string().nullish(),
    status: z.string().nullish(),
    name_en: z.string().nullish(),
    sort_order: z.coerce.number().int().nonnegative().nullish(),
    created_at: z.string().nullish(),
    updated_at: z.string().nullish(),
    // FE-CONSUME-001 f(BE-013 ㉒·已合):member_count(成分数·全成员计数)+ avg_pct_chg(全成员 pct_chg 均值·量纲 percent x.x·成员无行情剔均值但 count 照实)。
    member_count: z.number().nullish(),
    avg_pct_chg: num,
    members: z.array(themeMemberSchema).default([]),
  })
  .passthrough();
export type Theme = z.infer<typeof themeSchema>;

/** 普通 /themes 永不消费 AUTO；若后端漂移混入则按坏项诚实隐藏。 */
export const ordinaryThemeSchema = themeSchema.refine(
  (theme) => theme.kind?.toUpperCase() !== "AUTO",
);

/** K-31：独立 ADMIN 候选页的行统计与分页数字均禁止 coercion。 */
export const autoThemeCandidateSchema = themeSchema.extend({
  kind: z.literal("AUTO"),
  status: z.literal("ACTIVE"),
  sort_order: z.number().int().nonnegative().nullish(),
  member_count: z.number().int().nonnegative(),
  avg_pct_chg: z.number().finite().nullable(),
});
export const autoThemeCandidatePageSchema = z
  .object({
    rows: z.array(autoThemeCandidateSchema).max(50),
    total: z.number().int().nonnegative(),
    limit: z.number().int().min(1).max(100),
    offset: z.number().int().nonnegative(),
  })
  .strict();
export type AutoThemeCandidatePage = z.infer<
  typeof autoThemeCandidatePageSchema
>;

export const themeCreateSchema = z.object({
  name: z.string().trim().min(1).max(160),
  category: z.string().trim().max(80).nullable(),
  description: z.string().trim().nullable(),
  parent_id: z.number().int().positive().nullable(),
  kind: z.literal("USER"),
  sort_order: z.number().int().nonnegative(),
  status: z.literal("ACTIVE"),
});
export const themeUpdateSchema = themeCreateSchema.pick({ name: true, category: true, description: true, parent_id: true, sort_order: true });
export const themeMemberCreateSchema = z.object({
  ts_code: z.string().trim().min(1).max(24),
  stock_name: z.string().trim().max(160).nullable(),
  weight: z.number().finite().nullable(),
  source: z.literal("MANUAL"),
  note: z.string().trim().nullable(),
});
export type ThemeCreateInput = z.infer<typeof themeCreateSchema>;
export type ThemeUpdateInput = z.infer<typeof themeUpdateSchema>;
export type ThemeMemberCreateInput = z.infer<typeof themeMemberCreateSchema>;

/** /watchlist-groups:批6 Codex 核真字段 id/name/kind/theme_id;**无 pnl/count/desc**(数量前端从 watchlist group_id 聚合)。 */
export const watchlistGroupSchema = z
  .object({
    id: z.union([z.number(), z.string()]),
    name: z.string().nullish(),
    kind: z.string().nullish(),
    theme_id: z.union([z.number(), z.string()]).nullish(),
    account_id: z.union([z.number(), z.string()]).nullish(),
    description: z.string().nullish(),
    sort_order: z.coerce.number().int().nonnegative().nullish(),
    status: z.string().nullish(),
  })
  .passthrough();
export type WatchlistGroup = z.infer<typeof watchlistGroupSchema>;

export const watchlistGroupCreateSchema = z.object({
  name: z.string().trim().min(1).max(160),
  description: z.string().trim().max(2000).nullable(),
  kind: z.string().trim().min(1).max(40),
  theme_id: z.number().int().positive().nullable(),
  sort_order: z.number().int().nonnegative(),
  status: z.literal("ACTIVE"),
});
export const watchlistGroupUpdateSchema = watchlistGroupCreateSchema.pick({ name: true, description: true, kind: true, theme_id: true, sort_order: true });
export type WatchlistGroupCreateInput = z.infer<typeof watchlistGroupCreateSchema>;
export type WatchlistGroupUpdateInput = z.infer<typeof watchlistGroupUpdateSchema>;
