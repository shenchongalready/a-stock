import { z } from "zod";

/** 财务指标行(契约 Part B financial indicators,允许额外键)。GET /stocks/{code}/financial-indicators。 */
const num = z.coerce.number().finite().nullable().optional();
const requiredNum = z.number().int().nonnegative();

export const financialIndicatorRowSchema = z
  .object({
    ts_code: z.string(),
    end_date: z.string(),
    ann_date: z.string().nullish(),
    report_type: z.string().nullish(),
    roe: num,
    grossprofit_margin: num,
    netprofit_margin: num,
    debt_to_assets: num,
    current_ratio: num,
    quick_ratio: num,
    eps: num,
    bps: num,
    ocfps: num,
    created_at: z.string().nullish(),
    updated_at: z.string().nullish(),
  })
  .passthrough();
export type FinancialIndicatorRow = z.infer<typeof financialIndicatorRowSchema>;

/**
 * GET /analytics/stocks/{code}/financial-trends(微调单:Codex 核真 shape)。
 * `trends` 按指标 key 对象 `{latest,average,direction,improving,first,last}`;`series[]` 各期原始值。**后端无 yoy 字段** →
 * 同比改用 trends.{key}.direction/improving 显趋势方向(改善红/恶化绿),不伪造精确同比%(精确同比从 series 算 = P2 backlog)。
 */
export const financialTrendNodeSchema = z
  .object({
    latest: num,
    average: num,
    direction: z.string().nullish(),
    improving: z.boolean().nullish(),
    first: num,
    last: num,
  })
  .passthrough();
export type FinancialTrendNode = z.infer<typeof financialTrendNodeSchema>;
export const financialTrendsSchema = z
  .object({
    // analyze_financial_trends 恒返四键；缺键/错型是契约损坏，必须由 query error 承接。
    ts_code: z.string(),
    periods: requiredNum,
    trends: z.record(z.string(), financialTrendNodeSchema),
    series: z.array(z.record(z.string(), z.unknown())),
  })
  .passthrough();
export type FinancialTrends = z.infer<typeof financialTrendsSchema>;
