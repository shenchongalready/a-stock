import { z } from "zod";

const num = z.coerce.number().finite().nullable().optional();

export const alertRuleSchema = z
  .object({
    id: z.union([z.number(), z.string()]).nullish(),
    ts_code: z.string().nullish(),
    stock_name: z.string().nullish(),
    rule_type: z.string().nullish(),
    comparator: z.string().nullish(),
    threshold_value: num,
    params: z.unknown().nullish(),
    status: z.string().nullish(),
    cooldown_seconds: z.coerce.number().int().nonnegative().nullish(),
    notify_channels: z.string().nullish(),
    valid_until: z.string().nullish(),
    last_eval_price: num,
    last_distance: z.number().finite().nullable(),
    last_distance_unit: z.enum(["relative_ratio", "ratio_delta", "percentile_delta", "score_delta"]).nullable(),
    last_distance_pct: num,
    evaluation_status: z.string().nullish(),
  })
  .passthrough();
export type AlertRule = z.infer<typeof alertRuleSchema>;

export const alertRulePageSchema = z
  .object({
    rows: z.array(alertRuleSchema),
    total: z.number().int().nonnegative(),
    limit: z.number().int().min(1).max(500),
    offset: z.number().int().nonnegative(),
    price_basis: z.string().min(1),
  })
  .strict();
export type AlertRulePage = z.infer<typeof alertRulePageSchema>;

export const alertRuleTypeSchema = z.enum([
  "PRICE_REACH_BUY",
  "PRICE_REACH_SELL",
  "DROP_BELOW_COST_PCT",
  "STOP_LOSS",
  "TAKE_PROFIT",
  "VALUATION_LOW_PCTL",
  "MAJOR_NEGATIVE_EVENT",
]);
export const alertComparatorSchema = z.enum(["LTE", "GTE", "LT", "GT", "EQ"]);
export const alertRuleStatusSchema = z.enum(["ACTIVE", "PAUSED", "TRIGGERED", "EXPIRED"]);
export const alertRuleCreateSchema = z.object({
  ts_code: z.string().trim().min(5).max(24),
  stock_name: z.string().trim().max(160).nullish(),
  rule_type: alertRuleTypeSchema,
  comparator: alertComparatorSchema,
  threshold_value: z.number().finite().nonnegative().nullable(),
  cooldown_seconds: z.number().int().min(0).max(86_400),
  valid_until: z.string().trim().nullable(),
  status: alertRuleStatusSchema,
});
export const alertRuleUpdateSchema = alertRuleCreateSchema.pick({
  comparator: true,
  threshold_value: true,
  cooldown_seconds: true,
  valid_until: true,
  status: true,
});
export type AlertRuleCreateInput = z.infer<typeof alertRuleCreateSchema>;
export type AlertRuleUpdateInput = z.infer<typeof alertRuleUpdateSchema>;
