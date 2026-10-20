import { z } from "zod";

const num = z.coerce.number().finite().nullable().optional();

export const MAX_TRADE_JOURNAL_FILE_BYTES = 20 * 1024 * 1024;
const tradeJournalFileSchema = z.custom<File>(
  (value) => typeof File !== "undefined" && value instanceof File && value.size <= MAX_TRADE_JOURNAL_FILE_BYTES,
  { message: "流水文件无效或超过 20MiB" },
);
export const tradeJournalAnalyzeRequestSchema = z
  .object({
    file: tradeJournalFileSchema,
    persist_reviews: z.literal(true),
    account_id: z.number().int().positive(),
  })
  .strict();
export type TradeJournalAnalyzeRequest = z.infer<typeof tradeJournalAnalyzeRequestSchema>;

export const biasMetricSchema = z.object({ key: z.string().nullish(), label: z.string().nullish(), value: num, unit: z.string().nullish() }).passthrough();
export const biasProfileSchema = z
  .object({ win_rate: num, profit_loss_ratio: num, avg_holding_days: num, trade_frequency: num })
  .partial()
  .passthrough();
export const biasCardSchema = z
  .object({
    type: z.string().nullish(),
    severity: z.string().nullish(),
    score: num,
    evidence: z.string().nullish(),
    metric: z.string().nullish(),
    metrics: z.record(z.string(), z.unknown()).nullish(),
  })
  .passthrough();
export const biasAnalysisSchema = z
  .object({
    profile: z.union([biasProfileSchema, z.array(biasMetricSchema)]).nullish(),
    biases: z.array(biasCardSchema).default([]),
    cards: z.array(biasCardSchema).default([]),
    llm_used: z.boolean().nullish(),
    source: z.string().nullish(),
  })
  .passthrough();
export type BiasAnalysis = z.infer<typeof biasAnalysisSchema>;

export const shadowRuleSchema = z
  .object({
    rule: z.string().nullish(),
    description: z.string().nullish(),
    type: z.string().nullish(),
    params: z.record(z.string(), z.unknown()).nullish(),
    confidence: num,
    status: z.string().nullish(),
    evidence: z.string().nullish(),
    metrics: z.object({ roundtrips: num, avg_holding_days: num }).passthrough().nullish(),
    sources: z.array(z.object({ row_number: num }).passthrough()).default([]),
  })
  .passthrough();
export const shadowInferredStrategySchema = z
  .object({
    name: z.string().nullish(),
    summary: z.string().nullish(),
    template: z.string().nullish(),
    market_scope: z.string().nullish(),
    params: z.record(z.string(), z.unknown()).nullish(),
    confidence: num,
    rules: z.array(shadowRuleSchema).default([]),
  })
  .passthrough();
export const shadowAvsMetricSchema = z.object({ actual: num, shadow: num, delta: num }).passthrough();
export const shadowCompareSchema = z.object({ key: z.string().nullish(), label: z.string().nullish(), actual: num, shadow: num, delta: num }).passthrough();
export const shadowAccountSchema = z
  .object({
    inferred_strategy: shadowInferredStrategySchema.nullish(),
    actual_vs_shadow: z.record(z.string(), shadowAvsMetricSchema).nullish(),
    shadow_backtest_run_id: z.union([z.number(), z.string()]).nullish(),
    available: z.boolean().nullish(),
    rules: z.array(shadowRuleSchema).default([]),
    compare: z.array(shadowCompareSchema).default([]),
  })
  .passthrough();
export type ShadowAccount = z.infer<typeof shadowAccountSchema>;

export const confirmCheckSchema = z
  .object({
    key: z.string().nullish(),
    label: z.string().nullish(),
    status: z.enum(["pass", "warn", "fail"]).catch("warn"),
    message: z.string().nullish(),
  })
  .passthrough();
export type ConfirmCheck = z.infer<typeof confirmCheckSchema>;

export const confirmSimulateSchema = z
  .object({
    simulated: z.boolean(),
    verdict: z.enum(["ok", "warn", "block"]).catch("warn"),
    checks: z.array(confirmCheckSchema).default([]),
    context: z
      .object({ ts_code: z.string().nullish(), name: z.string().nullish(), last_price: num, pct_chg: num })
      .passthrough()
      .nullish(),
    preview: z
      .object({
        est_qty: num,
        est_cost: num,
        est_fees: num,
        position_impact: z.object({ before_weight: num, after_weight: num, cash_used: num }).passthrough().nullish(),
        risk_reward: z.object({ potential_gain: num, potential_loss: num, rr_ratio: num }).passthrough().nullish(),
      })
      .passthrough()
      .nullish(),
  })
  .passthrough();
export type ConfirmSimulateResult = z.infer<typeof confirmSimulateSchema>;
