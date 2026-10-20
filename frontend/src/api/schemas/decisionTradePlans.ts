import { z } from "zod";
import { citationSchema } from "./citation";

const num = z.coerce.number().finite().nullable().optional();

export const tradePlanStatusSchema = z.enum(["DRAFT", "ACTIVE", "QUEUED", "FILLED", "EXPIRED", "ABANDONED"]);
export type TradePlanStatus = z.infer<typeof tradePlanStatusSchema>;

export type TradePlanCapabilities = Readonly<{
  canAdjust: boolean;
  canConfirm: boolean;
  canFinalize: boolean;
  canLinkTrade: boolean;
}>;

const NO_ACTIONS: TradePlanCapabilities = Object.freeze({ canAdjust: false, canConfirm: false, canFinalize: false, canLinkTrade: false });
const DRAFT_ACTIONS: TradePlanCapabilities = Object.freeze({ canAdjust: true, canConfirm: true, canFinalize: true, canLinkTrade: false });
const OPEN_ACTIONS: TradePlanCapabilities = Object.freeze({ canAdjust: true, canConfirm: false, canFinalize: false, canLinkTrade: true });

/** 未知或缺失状态必须 fail-closed。 */
export function getTradePlanCapabilities(status: unknown): TradePlanCapabilities {
  if (status === "DRAFT") return DRAFT_ACTIONS;
  if (status === "ACTIVE" || status === "QUEUED") return OPEN_ACTIONS;
  return NO_ACTIONS;
}

export const tradePlanSchema = z
  .object({
    id: z.union([z.number(), z.string()]),
    ts_code: z.string().nullish(),
    stock_name: z.string().nullish(),
    direction: z.string().nullish(),
    status: tradePlanStatusSchema,
    plan_price: num,
    take_profit_price: num,
    stop_loss_price: num,
    target_weight: num,
    position_pct: num,
    realized_pnl_ratio: num,
    filled_shares: z.number().finite().nonnegative().nullable().optional(),
    fill_count: z.number().int().nonnegative().nullable().optional(),
    simulated_pnl: z.number().finite().nullable().optional(),
    simulated_return_ratio: z.number().finite().nullable().optional(),
    confidence: num,
    rationale: z.string().nullish(),
    citations: z.array(citationSchema).default([]),
    source_report_id: z.union([z.number(), z.string()]).nullish(),
    created_at: z.string().nullish(),
  })
  .passthrough();
export type TradePlan = z.infer<typeof tradePlanSchema>;

/** 成交回填只接受部分成交 QUEUED 或累计完成 FILLED。 */
export const linkTradePlanSchema = tradePlanSchema.extend({
  status: z.enum(["QUEUED", "FILLED"]),
  filled_shares: z.number().finite().nonnegative().nullable(),
  fill_count: z.number().int().nonnegative().nullable(),
  simulated_pnl: z.number().finite().nullable(),
  simulated_return_ratio: z.number().finite().nullable(),
});
export type LinkTradePlan = z.infer<typeof linkTradePlanSchema>;

export const tradePlanPageSchema = z.object({
  rows: z.array(tradePlanSchema),
  total: z.coerce.number().int().nonnegative(),
  limit: z.coerce.number().int().positive(),
  offset: z.coerce.number().int().nonnegative(),
});
export type TradePlanPage = z.infer<typeof tradePlanPageSchema>;

export const decisionJournalRowSchema = z
  .object({
    id: z.union([z.number(), z.string()]).nullish(),
    date: z.string().nullish(),
    ts_code: z.string().nullish(),
    stock_name: z.string().nullish(),
    direction: z.string().nullish(),
    plan_price: num,
    result: z.string().nullish(),
    verdict: z.string().nullish(),
    compliance: z.string().nullish(),
    realized_pnl: num,
    realized_pnl_ratio: num,
    status: z.string().nullish(),
    rationale: z.string().nullish(),
  })
  .passthrough();
export type DecisionJournalRow = z.infer<typeof decisionJournalRowSchema>;

export const decisionJournalSummarySchema = z
  .object({
    count: num,
    win_rate: num,
    avg_pnl: num,
    compliance_rate: num,
    total_plans: num,
    filled_plans: num,
    profitable_filled_plans: num,
    avg_realized_pnl: num,
    total_realized_pnl: z.number().finite().nullable(),
    advice_win_rate: num,
    adoption_rate: num,
  })
  .passthrough();
export const decisionJournalBySymbolSchema = z
  .object({ ts_code: z.string().nullish(), stock_name: z.string().nullish(), count: num, win_rate: num, realized_pnl: num })
  .passthrough();
export const decisionJournalSchema = z
  .object({
    summary: decisionJournalSummarySchema.nullish(),
    by_symbol: z.array(decisionJournalBySymbolSchema).default([]),
    recent: z.array(decisionJournalRowSchema).default([]),
  })
  .passthrough();
export type DecisionJournal = z.infer<typeof decisionJournalSchema>;
