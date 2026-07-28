import { z } from "zod";

/**
 * 市场域:行业资金流(板块热力数据源)。端点 = GET /market/industry-fund-flow(FE-HANDOFF-029,
 * 非 /quote/fund-flow/industry——后者是单行业详情)。字段:code/name/pct_chg/main_net_amt/...
 * 市场宽度涨跌家数见 FE-HANDOFF-027④,后端没回 → 占位/降级、不伪造。
 */
const num = z.coerce.number().finite().nullable().optional();

export const industryFundFlowSourceSchema = z
  .enum(["eastmoney_push2", "ths_hyzjl", "stockstar_fallback", "none"])
  .catch("none");
export type IndustryFundFlowSource = z.infer<typeof industryFundFlowSourceSchema>;

export const industryFundFlowSourceQualitySchema = z
  .enum(["live", "degraded_semantics", "stale_cache", "unavailable"])
  .catch("unavailable");
export type IndustryFundFlowSourceQuality = z.infer<typeof industryFundFlowSourceQualitySchema>;

export const industryFundFlowItemSchema = z
  .object({
    code: z.string().nullish(),
    name: z.string(),
    pct_chg: num,
    main_net_amt: num,
    main_net_pct: num,
    super_big_net: num,
    leader_name: z.string().nullish(),
    leader_pct_chg: num,
  })
  .passthrough();
export type IndustryFundFlowItem = z.infer<typeof industryFundFlowItemSchema>;

export const industryFundFlowSchema = z
  .object({
    items: z.array(industryFundFlowItemSchema).default([]),
    source: industryFundFlowSourceSchema,
    source_quality: industryFundFlowSourceQualitySchema,
    error: z.string().nullish(),
    fetched_at: z.string().nullish(),
  })
  .passthrough();
export type IndustryFundFlow = z.infer<typeof industryFundFlowSchema>;

/** 市场宽度(批3 C:接 /analytics/market/breadth;涨跌家数 + 涨停跌停,红涨绿跌)。 */
export const marketBreadthSchema = z
  .object({
    advancing: num,
    declining: num,
    unchanged: num,
    limit_up: num,
    limit_down: num,
    total: num,
    trade_date: z.string().nullish(),
    limit_rows: z.coerce.number().int().nonnegative().catch(0),
    limit_data_status: z.enum(["ok", "partial", "missing"]).catch("missing"),
  })
  .passthrough();
export type MarketBreadth = z.infer<typeof marketBreadthSchema>;

/* ── 市场页 P2-3:hot/concepts/events;已按 FE-HANDOFF-031 真 shape 校准(Codex smoke)。 ── */

/** /hot/stocks:热度榜(排名 order / 标的 / 涨跌幅 / 热度分 hot_score;真后端无 price)。 */
export const hotStockSchema = z
  // 批5 Codex 核:热度榜有 concept_tags[]/reason_tags[]/popularity_tag(无 industry → 标签用 concept_tags、不伪造行业)。
  .object({
    ts_code: z.string().nullish(),
    name: z.string().nullish(),
    pct_chg: num,
    hot_score: num,
    order: num,
    concept_tags: z.array(z.string()).default([]),
    reason_tags: z.array(z.string()).default([]),
    popularity_tag: z.string().nullish(),
  })
  .passthrough();
export type HotStock = z.infer<typeof hotStockSchema>;

/** /hot/stocks envelope:保留抓取时点，禁止在 hook 解包时丢 provenance。 */
export const hotStocksResponseSchema = z
  .object({
    items: z.array(hotStockSchema).default([]),
    fetched_at: z.string().nullish(),
  })
  .passthrough();
export type HotStocksResponse = z.infer<typeof hotStocksResponseSchema>;

/** /hot/concepts:概念扩散(概念层 concept/count/stocks[];涨跌幅在 stocks 成分里)。 */
export const conceptStockSchema = z.object({ ts_code: z.string().nullish(), name: z.string().nullish(), pct_chg: num }).passthrough();
export const hotConceptSchema = z
  .object({
    concept: z.string().nullish(),
    code: z.string().nullish(),
    count: num,
    hot_score: num,
    stocks: z.array(conceptStockSchema).default([]),
  })
  .passthrough();
export type HotConcept = z.infer<typeof hotConceptSchema>;

/** /hot/concepts envelope:概念行与抓取时点同一响应消费。 */
export const hotConceptsResponseSchema = z
  .object({
    items: z.array(hotConceptSchema).default([]),
    fetched_at: z.string().nullish(),
  })
  .passthrough();
export type HotConceptsResponse = z.infer<typeof hotConceptsResponseSchema>;

/**
 * /events/chains:事件链。**FE-HANDOFF-031:`narrative` 是 object(非字符串)**——
 * level=`narrative.impact_level`、title=`narrative.name`;target 用 `stock_name`/`impact_direction`。
 * (旧推断把 narrative 当字符串 → 事件链恒空 bug。)
 */
export const eventNarrativeSchema = z
  // 批5 Codex 核:narrative 有 category(宏观叙事分类,非 narrative_type)+ confidence。
  .object({ impact_level: z.string().nullish(), name: z.string().nullish(), summary: z.string().nullish(), narrative: z.string().nullish(), category: z.string().nullish(), confidence: num })
  .passthrough();
// P2-B:target 去 pct_chg(Codex 未列、设计 target 不带涨跌幅 → 疑造假)。
// FE-5(K-4):+mapping_id(响应顶层·由 impact metadata 补齐,存量 legacy=null 常态)+ mapping_confidence(现成列 0-1)。
export const eventTargetSchema = z
  .object({
    ts_code: z.string().nullish(),
    stock_name: z.string().nullish(),
    name: z.string().nullish(),
    impact_direction: z.string().nullish(),
    mapping_id: z.union([z.string(), z.number()]).nullish(),
    mapping_confidence: z.coerce.number().finite().nullable().optional(),
  })
  .passthrough();
// P2-B:催化剂类型真字段是 event_type(非 type,旧字段恒不渲)。
export const catalystSchema = z
  .object({ event_type: z.string().nullish(), type: z.string().nullish(), title: z.string().nullish(), time: z.string().nullish(), confidence: num, targets: z.array(eventTargetSchema).default([]) })
  .passthrough();
export const eventChainSchema = z
  .object({
    id: z.union([z.number(), z.string()]).nullish(),
    narrative: eventNarrativeSchema.nullish(),
    confidence: num,
    catalysts: z.array(catalystSchema).default([]),
  })
  .passthrough();
export type EventChain = z.infer<typeof eventChainSchema>;

/** /events/chains envelope:分页元数据与响应生成时点均为承重字段。 */
export const eventChainsResponseSchema = z
  .object({
    rows: z.array(eventChainSchema).default([]),
    total: z.coerce.number().int().nonnegative().catch(0),
    limit: z.coerce.number().int().positive().catch(20),
    offset: z.coerce.number().int().nonnegative().catch(0),
    generated_at: z.string().nullish(),
  })
  .passthrough();
export type EventChainsResponse = z.infer<typeof eventChainsResponseSchema>;

/** GET /macro/event-probabilities(批5:Polymarket 概率温度计接真;question/outcome/probability/end_date + disclaimer)。 */
export const macroEventProbRowSchema = z
  .object({ question: z.string().nullish(), outcome: z.string().nullish(), probability: num, end_date: z.string().nullish() })
  .passthrough();
export const macroEventProbabilitiesSchema = z
  .object({ disclaimer: z.string().nullish(), rows: z.array(macroEventProbRowSchema).default([]) })
  .passthrough();
export type MacroEventProbabilities = z.infer<typeof macroEventProbabilitiesSchema>;
