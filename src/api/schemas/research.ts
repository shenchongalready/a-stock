import { z } from "zod";
import { citationSchema } from "./citation";

/** 研究结论 + 建议追踪(契约 Part B research conclusions / recommendations)。 */
const strOrNum = z.union([z.string(), z.number()]);

export const conclusionRowSchema = z.object({
  factor: z.string().nullish(),
  key: z.string().nullish(),
  label: z.string().nullish(),
  effectiveness: z.string().nullish(),
  conclusion: z.string().nullish(),
  warning: z.string().nullish(),
  samples: z.number().nullish(),
  dates: z.number().nullish(),
  validated: z.number().nullish(),
  pending: z.number().nullish(),
  horizon_days: z.number().nullish(),
  window_days: z.number().nullish(),
  days: z.number().nullish(),
  win_rate: z.number().nullish(),
  mean_rank_ic: z.number().nullish(),
  positive_rank_ic_ratio: z.number().nullish(),
  mean_spread: z.number().nullish(),
  top_beats_bottom_ratio: z.number().nullish(),
  avg_score: z.number().nullish(),
  avg_t1_return_pct: z.number().nullish(),
  avg_t5_return_pct: z.number().nullish(),
  research_weight: z.number().nullish(),
  confidence: z.number().nullish(),
  audit_id: strOrNum.nullish(),
  citations: z.array(citationSchema).nullish(),
});
export type ConclusionRow = z.infer<typeof conclusionRowSchema>;

export const factorConclusionsSchema = z.object({
  horizon_days: z.number().nullish(),
  window_days: z.number().nullish(),
  items: z.array(conclusionRowSchema).default([]),
  strong_factors: z.array(conclusionRowSchema).default([]),
  weak_factors: z.array(conclusionRowSchema).default([]),
  errors: z.array(z.object({ factor: z.string().nullish(), error: z.string().nullish() })).default([]),
});
export type FactorConclusions = z.infer<typeof factorConclusionsSchema>;

export const eventConclusionsSchema = z.object({
  ts_code: z.string().nullish(),
  days: z.number().nullish(),
  samples: z.number().nullish(),
  source_conclusions: z.array(conclusionRowSchema).default([]),
  event_type_conclusions: z.array(conclusionRowSchema).default([]),
  highlights: z.record(z.string(), z.unknown()).default({}),
});
export type EventConclusions = z.infer<typeof eventConclusionsSchema>;

export const recommendationRowSchema = z.object({
  id: z.number(),
  ts_code: z.string(),
  action: z.string(),
  rationale: z.string().nullish(),
  status: z.string(),
  recommended_at: z.string(),
  reference_price: z.number().nullish(),
  target_price: z.number().nullish(),
  actual_return: z.number().nullish(),
  evaluated_at: z.string().nullish(),
  notes: z.string().nullish(),
});
export type RecommendationRow = z.infer<typeof recommendationRowSchema>;

export const recommendationStatsSchema = z.object({
  total_evaluated: z.number().default(0),
  success: z.number().default(0),
  failed: z.number().default(0),
  evaluated: z.number().default(0),
  win_rate: z.number().nullish(),
  avg_return: z.number().nullish(),
});
export type RecommendationStats = z.infer<typeof recommendationStatsSchema>;

export const recommendationEvaluateSchema = z.object({
  evaluated_count: z.number().default(0),
  details: z
    .array(
      z.object({
        id: z.number().nullish(),
        skipped: z.boolean().nullish(),
        reason: z.string().nullish(),
        actual_return: z.number().nullish(),
        floating_return: z.number().nullish(),
        due_date: z.string().nullish(),
        status: z.string().nullish(),
      }),
    )
    .default([]),
});
export type RecommendationEvaluate = z.infer<typeof recommendationEvaluateSchema>;

/** /tasks:研究运行任务(AgentRunTimeline:name/type/状态/进度/step)。待 v2 CONTRACT-SYNC。 */
export const researchTaskSchema = z
  .object({
    id: z.union([z.number(), z.string()]).nullish(),
    task_type: z.string().nullish(),
    status: z.string().nullish(),
    // FE-HANDOFF-032 真字段:进度用 current/total、阶段用 current_stage、结果/错误。
    current_stage: z.string().nullish(),
    progress_current: z.number().nullish(),
    progress_total: z.number().nullish(),
    result: z.unknown().nullish(),
    error_summary: z.string().nullish(),
    created_at: z.string().nullish(),
    // 旧字段保留 nullish(向后兼容,新后端无)。
    name: z.string().nullish(),
    progress: z.number().nullish(),
    step: z.string().nullish(),
  })
  .passthrough();
export type ResearchTask = z.infer<typeof researchTaskSchema>;

/** /analytics/market/regime:市场状态(归研究中心 labRegime,非市场页)。待 v2 CONTRACT-SYNC。 */
const rnum = z.coerce.number().finite().nullable().optional();
export const factorDirectionSchema = z
  .object({ factor: z.string().nullish(), return_1y: rnum, t_stat: rnum, ir: rnum, direction: z.string().nullish() })
  .passthrough();
export const marketRegimeSchema = z
  .object({
    // FE-HANDOFF-032 真字段。
    market_label: z.string().nullish(),
    market_phase: z.string().nullish(),
    query_mode: z.string().nullish(),
    confidence: rnum,
    // FE-HANDOFF-033:signals 是 object(信号名→值)、style_tilts 是 string[]。
    signals: z.record(z.string(), z.unknown()).default({}),
    style_tilts: z.array(z.string()).default([]),
    factor_direction: z.array(factorDirectionSchema).default([]),
    snapshot: z.unknown().nullish(),
  })
  .passthrough();
export type MarketRegime = z.infer<typeof marketRegimeSchema>;

/** GET /research/stocks/{code}/signals:机构研报评级(补接单 B6;Codex 核字段)。summary 共识 + items 逐机构。 */
export const researchSignalItemSchema = z
  .object({
    org_name: z.string().nullish(),
    publish_date: z.string().nullish(),
    rating: z.string().nullish(),
    rating_change: z.string().nullish(),
    target_price: rnum,
  })
  .passthrough();
/**
 * FUNC-004 P1-3:target_price_consensus 真形=**对象**(eastmoney_research_service:623——
 * {count,low,high,avg_low,avg_high,avg_mid,sources[:8]}·空记录时五统计键 null·后端单测断言对象)。
 * 原 rnum 臆造 number:真响应对象撞 coerce 炸 → parseOr 整包退 {items:[]} → 机构评级面自上线恒空。
 * 装饰字段整体 .catch(null)(§4 承重/装饰分层):再漂移只丢共识,不连坐机构列表。
 */
export const targetPriceConsensusSchema = z
  .object({
    count: rnum,
    low: rnum,
    high: rnum,
    avg_low: rnum,
    avg_high: rnum,
    avg_mid: rnum,
    sources: z.array(z.record(z.string(), z.unknown())).nullish(),
  })
  .passthrough()
  .nullish()
  .catch(null);
export type TargetPriceConsensus = z.infer<typeof targetPriceConsensusSchema>;
export const researchSignalsSchema = z
  .object({
    summary: z
      .object({
        latest_rating: z.string().nullish(),
        consensus: z.string().nullish(),
        target_price_consensus: targetPriceConsensusSchema,
        forecast_consensus: z.unknown().nullish(),
        rating_distribution: z.record(z.string(), z.unknown()).nullish(),
      })
      .passthrough()
      .nullish(),
    items: z.array(researchSignalItemSchema).default([]),
  })
  .passthrough();
export type ResearchSignals = z.infer<typeof researchSignalsSchema>;
