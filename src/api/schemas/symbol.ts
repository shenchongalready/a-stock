import { z } from "zod";
import { projectPublicAnnouncementMetrics, publicProviderError } from "@/lib/publicError";

/** 个股域 zod —— 字段对齐真后端(FE-HANDOFF-030 smoke)。nullish + passthrough 容错。 */
const num = z.coerce.number().finite().nullable().optional();
const requiredNum = z.number().int().nonnegative();

/** /quote/intraday/{code}:分时。point.time = 纯 HH:MM:SS;分时点在 today_points/previous_points;昨收 prev_close。
 * QA-N2:真后端 source.notes = list[str](intraday_quote_service 的 source_notes 恒为数组),
 * 旧 `notes: z.string()` 使整包 parse 失败 → parseOr 恒退空(200 + 58 点仍显「暂无行情数据」);
 * source 后端模型为 dict|str|null。装饰性 source 只降级 null、坏点逐点丢弃,均不放倒承重点数组。 */
export const intradayPointSchema = z
  .object({ time: z.string(), price: num, avg_price: num, volume: num, amount: num })
  .passthrough();
const intradayPoints = z
  .array(intradayPointSchema.nullable().catch(null))
  .default([])
  .transform((pts) => pts.filter((p): p is z.infer<typeof intradayPointSchema> => p != null));
export const intradayResponseSchema = z
  .object({
    ts_code: z.string().nullish(),
    trade_date: z.string().nullish(),
    prev_trade_date: z.string().nullish(),
    prev_close: num,
    today_points: intradayPoints,
    previous_points: intradayPoints,
    source: z
      .union([
        z.object({ primary: z.string().nullish(), fallback: z.string().nullish(), notes: z.union([z.array(z.string()), z.string()]).nullish() }).passthrough(),
        z.string(),
      ])
      .nullish()
      .catch(null),
    fetched_at: z.string().nullish(),
  })
  .passthrough();
export type IntradayResponse = z.infer<typeof intradayResponseSchema>;
export type IntradayPoint = z.infer<typeof intradayPointSchema>;

/** /stocks/{code}/daily-quotes:日 K。FE-CONSUME-001 b:批量端点含 ts_code(分组)+ pre_close/pct_chg/amount(openapi DailyQuoteRow)。 */
export const dailyQuoteRowSchema = z
  .object({ ts_code: z.string().nullish(), trade_date: z.string(), open: num, high: num, low: num, close: num, pre_close: num, pct_chg: num, vol: num, amount: num })
  .passthrough();
export type DailyQuoteRow = z.infer<typeof dailyQuoteRowSchema>;

/** /analytics/stocks/{code}/risk-score:风险拆解用 breakdown。 */
export const riskScoreSchema = z
  .object({
    score: num,
    grade: z.string().nullish(),
    breakdown: z.array(z.object({ factor: z.string().nullish(), delta: num }).passthrough()).default([]),
    input: z.unknown().nullish(),
  })
  .passthrough();
export type RiskScore = z.infer<typeof riskScoreSchema>;

/** /analytics/stocks/{code}/valuation-verdict:有 verdict/pe_ttm/peg/pe_anchor/anchor_deviation。
 * 复审:pb/总市值 改接 /quote/realtime、估值分位 改接 /valuation-percentile、industry 改接 /stocks/{code}(均非本端点)。 */
export const valuationVerdictSchema = z
  .object({
    verdict: z.string().nullish(),
    pe_ttm: num,
    peg: num,
    pe_anchor: num,
    anchor_deviation_pct: num,
    years_to_anchor: num,
    samples: num,
    reason: z.array(z.string()).default([]),
  })
  .passthrough();
export type ValuationVerdict = z.infer<typeof valuationVerdictSchema>;

/** GET /stocks/{code}:个股基本信息(FE-FIDELITY 批2 复审:industry 来源,Codex 核真有 industry/sw_industry_l1~l3)。 */
export const stockInfoSchema = z
  .object({
    ts_code: z.string().nullish(),
    name: z.string().nullish(),
    industry: z.string().nullish(),
    sw_industry_l1: z.string().nullish(),
    sw_industry_l2: z.string().nullish(),
    sw_industry_l3: z.string().nullish(),
  })
  .passthrough();
export type StockInfo = z.infer<typeof stockInfoSchema>;

/** GET /analytics/stocks/{code}/valuation-percentile:估值分位(微调单:Codex 核真 shape = percentiles 嵌套对象,非扁平)。 */
const pctNodeSchema = z
  .object({ current: num, percentile: num, min: num, max: num, median: num, samples: num })
  .passthrough();
export const valuationPercentileSchema = z
  .object({
    // 后端恒有骨架；缺承重键必须 strict parse 失败，不能伪装成真空。
    ts_code: z.string(),
    window_days: num,
    samples: requiredNum,
    latest_trade_date: z.string().nullish(),
    percentiles: z
      .object({ pe_ttm: pctNodeSchema.nullish(), pb: pctNodeSchema.nullish(), ps_ttm: pctNodeSchema.nullish(), dv_ttm: pctNodeSchema.nullish() })
      .partial()
      .passthrough(),
  })
  .passthrough();
export type ValuationPercentile = z.infer<typeof valuationPercentileSchema>;

/** /analytics/stocks/{code}/factors:分位 0–100 + composite + freshness 五态(对接 PM-3b 物化)。 */
export const factorSnapshotItemSchema = z
  // FE-FIDELITY 批2 复审:Codex 核 factors 项真有 score/direction/confidence、**无 grade** → 等级用 score、变色用 direction、挂 confidence;不收 grade。
  .object({ key: z.string().nullish(), label: z.string().nullish(), percentile: num, value: num, zoo: z.string().nullish(), score: num, direction: z.string().nullish(), confidence: num })
  .passthrough();
export const factorSnapshotSchema = z
  .object({
    ts_code: z.string().nullish(),
    factors: z.array(factorSnapshotItemSchema).default([]),
    composite_score: num,
    composite_direction: z.string().nullish(),
    data_as_of: z.string().nullish(),
    latest_data_date: z.string().nullish(),
    generated_at: z.string().nullish(),
    freshness: z.string().nullish(),
  })
  .passthrough();
export type FactorSnapshot = z.infer<typeof factorSnapshotSchema>;

/** /quote/fund-flow/{code}:个股分钟资金。主力净额从 summary/latest/main_net_sum 取;error 非空→降级。 */
export const fundFlowSchema = z
  .object({
    main_net_sum: num,
    summary: z.record(z.string(), z.unknown()).nullish(),
    latest: z.record(z.string(), z.unknown()).nullish(),
    // FE-FIDELITY 批2 复审:近5日序列用既有 points[](main_net…);Codex 核真机不稳(klt=101&limit=5 常 0~1 点)→ 有几点渲几点 + 标注不全,不假装5日。
    points: z.array(z.record(z.string(), z.unknown())).default([]),
    // 上游 error 原文不可信；parse 后 cache/UI 只保留固定安全分类。
    error: z.unknown().nullish().transform(publicProviderError).optional(),
    provider: z.string().nullish(),
    source_quality: z.string().nullish(),
    fetched_at: z.string().nullish(),
  })
  .passthrough();
export type FundFlow = z.infer<typeof fundFlowSchema>;

/** /technical/{code}/signals:signals 空时用 snapshot 显均线/MACD/RSI。 */
export const technicalSignalsSchema = z
  .object({
    signals: z.array(z.object({ name: z.string().nullish(), value: z.string().nullish(), bias: z.string().nullish(), direction: z.string().nullish(), type: z.string().nullish() }).passthrough()).default([]),
    snapshot: z
      .object({ ma5: num, ma20: num, ma60: num, macd_dif: num, macd_dea: num, rsi14: num, boll_upper: num, boll_lower: num })
      .partial()
      .nullish(),
    latest_close: num,
    latest_date: z.string().nullish(),
  })
  .passthrough();
export type TechnicalSignals = z.infer<typeof technicalSignalsSchema>;

/** /market/dragon-tiger:unwrapList(items)。FE-HANDOFF-031:净额字段 `net_buy_amt`(非 net_amt)、参数 `page_size`(非 limit)。 */
export const dragonTigerRowSchema = z
  .object({ ts_code: z.string().nullish(), name: z.string().nullish(), reason: z.string().nullish(), net_buy_amt: num, trade_date: z.string().nullish() })
  .passthrough();
export type DragonTigerRow = z.infer<typeof dragonTigerRowSchema>;

/** /events/by-stock/{code}:个股事件影响。 */
export const eventImpactSchema = z
  .object({
    event_title: z.string().nullish(),
    event_summary: z.string().nullish(),
    impact_direction: z.string().nullish(),
    impact_level: z.string().nullish(),
    // FE-HANDOFF-033:market_validation 是 object(非 string)。
    market_validation: z.object({ status: z.string().nullish(), summary: z.string().nullish(), window: z.string().nullish(), return_pct: z.coerce.number().finite().nullish() }).passthrough().nullish(),
    event_date: z.string().nullish(),
  })
  .passthrough();
export type EventImpact = z.infer<typeof eventImpactSchema>;

/** GET /analytics/stocks/{code}/announcement-insights:公告洞察(补接单;Codex 核字段 announcement_type/title/key_points/metrics/risk_level)。 */
export const announcementInsightSchema = z
  .object({
    announcement_type: z.string().nullish(),
    title: z.string().nullish(),
    ann_date: z.string().nullish(),
    key_points: z.array(z.string()).nullish(),
    // metrics 是混合业务读数与 parser 内脏；只让正向白名单投影进入 cache/UI。
    metrics: z.unknown().nullish().transform(projectPublicAnnouncementMetrics),
    risk_level: z.string().nullish(),
  })
  .passthrough();
export type AnnouncementInsight = z.infer<typeof announcementInsightSchema>;

/** GET /analytics/stocks/{code}/industry-comparison:行业对标(补接单 B7,Codex 核真 shape)。
 * comparison 嵌套 Record<指标,{target,industry_avg,industry_median,rank_pct,samples}>;peers[] 无 ROE(显 PE/PB)。 */
export const industryCompNodeSchema = z
  .object({ target: num, industry_avg: num, industry_median: num, rank_pct: num, samples: num })
  .passthrough();
export const industryComparisonPeerSchema = z
  .object({ ts_code: z.string().nullish(), name: z.string().nullish(), pe_ttm: num, pb: num, total_mv: num, ps_ttm: num, dv_ttm: num })
  .passthrough();
export const industryComparisonSchema = z
  .object({
    ts_code: z.string().nullish(),
    name: z.string().nullish(),
    industry: z.string().nullish(),
    comparison: z
      .object({ pe_ttm: industryCompNodeSchema.nullish(), pb: industryCompNodeSchema.nullish(), ps_ttm: industryCompNodeSchema.nullish(), dv_ttm: industryCompNodeSchema.nullish(), total_mv: industryCompNodeSchema.nullish() })
      .partial()
      .passthrough()
      .nullish(),
    peers: z.array(industryComparisonPeerSchema).default([]),
  })
  .passthrough();
export type IndustryComparison = z.infer<typeof industryComparisonSchema>;

/** POST /llm/chat:研判副驾。答案按 provenance 显来源。 */
export const llmChatResponseSchema = z
  .object({
    content: z.string().default(""),
    model: z.string().nullish(),
    provider: z.string().nullish(),
    audit_id: z.union([z.string(), z.number()]).nullish(),
    latency_ms: num,
  })
  .passthrough();
export type LlmChatResponse = z.infer<typeof llmChatResponseSchema>;
