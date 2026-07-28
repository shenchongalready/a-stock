import { z } from "zod";

/** 组合估值(契约 Part B portfolioValuation;数字字段 coerce+finite+nullable)。 */
const num = z.coerce.number().finite().nullable().optional();

export const portfolioValuationDetailSchema = z.object({
  ts_code: z.string(),
  latest_trade_date: z.string().nullish(),
  pe_ttm: num,
  pb: num,
  pb_lf: num,
  growth_pct: num,
  peg: num,
  pe_anchor: num,
  anchor_deviation_pct: num,
  years_to_anchor: num,
  verdict: z.string().nullish(),
  reason: z.array(z.string()).default([]),
  samples: z.number().nullish(),
  fetched_at: z.string().nullish(),
  valuation_percentile: num,
  pe_percentile: num,
  pb_percentile: num,
});
export type PortfolioValuationDetail = z.infer<typeof portfolioValuationDetailSchema>;

export const portfolioValuationSchema = z.object({
  details: z.array(portfolioValuationDetailSchema).default([]),
  summary: z
    .object({
      verdict_counts: z.record(z.string(), z.number()).default({}),
      cheapest: z.array(portfolioValuationDetailSchema).default([]),
      most_expensive: z.array(portfolioValuationDetailSchema).default([]),
    })
    .default({ verdict_counts: {}, cheapest: [], most_expensive: [] }),
  fetched_at: z.string().nullish(),
});
export type PortfolioValuation = z.infer<typeof portfolioValuationSchema>;

/* ── 组合 P2-5 批 A:账户/持仓/流水/复盘 容错推断,**待 v2 批 CONTRACT-SYNC 校准**(本页不 smoke)。 ── */

/** /investment-accounts:账户列表(切换器)。 */
export const investmentAccountSchema = z
  .object({
    id: z.union([z.number(), z.string()]),
    // FE-HANDOFF-032:account_name/broker_name/cash_balance(旧 name/broker 保 nullish)。
    account_name: z.string().nullish(),
    broker_name: z.string().nullish(),
    cash_balance: num,
    name: z.string().nullish(),
    broker: z.string().nullish(),
    total_assets: num,
    is_default: z.boolean().nullish(),
  })
  .passthrough();
export type InvestmentAccount = z.infer<typeof investmentAccountSchema>;

/** /investment-accounts/positions:持仓(030/032:avg_cost/latest_price/floating_pnl_ratio)。 */
export const positionRowSchema = z
  .object({
    ts_code: z.string().nullish(),
    stock_name: z.string().nullish(),
    quantity: num,
    avg_cost: num,
    latest_price: num,
    cost_price: num,
    current_price: num,
    market_value: num,
    floating_pnl: num,
    floating_pnl_ratio: num,
    weight: num,
    // FE-F4-PRICE-SOURCE(FUNC-004 P1-2):后端行情失败回退 latest_price 并诚实返
    // price_source="stored"/quote_time=null(account_workspace_service:344);
    // "realtime" 时 quote_time 为行情时点。前端据此标注存量价,不冒充现价。
    price_source: z.string().nullish(),
    quote_time: z.string().nullish(),
  })
  .passthrough();
export type PositionRow = z.infer<typeof positionRowSchema>;

/** /trades:成交流水(FE-HANDOFF-032:`side` 非 direction)。 */
export const ledgerRowSchema = z
  .object({
    id: z.union([z.number(), z.string()]).nullish(),
    trade_date: z.string().nullish(),
    side: z.string().nullish(),
    direction: z.string().nullish(),
    ts_code: z.string().nullish(),
    stock_name: z.string().nullish(),
    quantity: num,
    price: num,
    amount: num,
  })
  .passthrough();
export type LedgerRow = z.infer<typeof ledgerRowSchema>;

/** /cash-flows:canonical AccountCashFlow 14 字段(FE-HANDOFF-032)。 */
export const cashFlowRowSchema = z
  .object({
    id: z.union([z.number(), z.string()]).nullish(),
    user_id: z.union([z.number(), z.string()]).nullish(),
    account_id: z.union([z.number(), z.string()]).nullish(),
    flow_type: z.string().nullish(),
    flow_date: z.string().nullish(),
    amount: num,
    currency: z.string().nullish(),
    ts_code: z.string().nullish(),
    note: z.string().nullish(),
    created_at: z.string().nullish(),
    updated_at: z.string().nullish(),
    source: z.string().nullish(),
    status: z.string().nullish(),
    account_name: z.string().nullish(),
    // 旧字段保 nullish(视图回退)。
    description: z.string().nullish(),
    balance: num,
  })
  .passthrough();
export type CashFlowRow = z.infer<typeof cashFlowRowSchema>;

/** /reviews:交易复盘(FE-HANDOFF-032:mistake_tags/lesson/next_action/score/llm_summary + trade side/price/quantity)。 */
export const reviewRowSchema = z
  .object({
    id: z.union([z.number(), z.string()]).nullish(),
    ts_code: z.string().nullish(),
    stock_name: z.string().nullish(),
    side: z.string().nullish(),
    direction: z.string().nullish(),
    price: num,
    quantity: num,
    mistake_tags: z.string().nullish(),
    lesson: z.string().nullish(),
    next_action: z.string().nullish(),
    score: num,
    llm_summary: z.string().nullish(),
    // 批4 Codex 核:reviews 真有 reason(当初理由)/confidence_score/emotion_score;无 plan/result 结构 → 计划占位。
    reason: z.string().nullish(),
    confidence_score: num,
    emotion_score: num,
    rationale: z.string().nullish(),
    plan: z.string().nullish(),
    result: z.string().nullish(),
    realized_pnl: num,
  })
  .passthrough();
export type ReviewRow = z.infer<typeof reviewRowSchema>;

/** K-30:复盘 opt-in 快照 keyset 分页；顶层承重字段严格、非 coercive。 */
export const portfolioReviewPageSchema = z
  .object({
    items: z.array(reviewRowSchema),
    total: z.number().int().nonnegative(),
    limit: z.number().int().min(1).max(100),
    has_more: z.boolean(),
    next_cursor: z.string().min(1).nullable(),
  })
  .strict()
  .superRefine((page, ctx) => {
    if (page.items.length > page.limit) {
      ctx.addIssue({ code: "custom", path: ["items"], message: "items exceeds limit" });
    }
    if (page.has_more !== (page.next_cursor !== null)) {
      ctx.addIssue({ code: "custom", path: ["next_cursor"], message: "cursor state mismatch" });
    }
  });
export type PortfolioReviewPage = z.infer<typeof portfolioReviewPageSchema>;

/* ── 组合 P2-5 批 B:对标/回测/风险/归因/调仓 容错推断,**待 v2 批 CONTRACT-SYNC 校准**(本页不 smoke)。 ── */

/** 行业暴露(组合估值用,pfValExp)。 */
// FE-F2-PORTFOLIO-TRUTH ③:行业暴露真形(account_workspace_service:519)——weight/asset_weight 均 0-1 小数;
// ★后端不存在 benchmark_weight/active(原两键为臆造,已删=不渲不造)。
export const industryExposureSchema = z
  .object({ industry: z.string().nullish(), market_value: num, weight: num, asset_weight: num })
  .passthrough();
export type IndustryExposure = z.infer<typeof industryExposureSchema>;
/** rebalance.active_exposure 专用(调仓端点自带 benchmark/active 语义·与行业暴露真形不同源,乙面不动)。 */
export const activeExposureSchema = z.object({ industry: z.string().nullish(), weight: num, benchmark_weight: num, active: num }).passthrough();

/** 对标 vs 沪深300(`benchRows`;跨端缺口⑤,缺则占位)。 */
export const benchRowSchema = z.object({ metric: z.string().nullish(), portfolio: num, benchmark: num, excess: num }).passthrough();

/** 回测(`pfBtMetrics` + `btEquity`;批4 Codex 核补 summary + benchmark 子对象)。 */
export const backtestMetricSchema = z.object({ key: z.string().nullish(), label: z.string().nullish(), value: num, unit: z.string().nullish() }).passthrough();
export const equityPointSchema = z.object({ date: z.string(), value: num }).passthrough();
export const backtestSummarySchema = z
  .object({ total_return: num, annual_return: num, max_drawdown: num, volatility: num, sharpe: num, final_equity: num, note: z.string().nullish() })
  .passthrough();
/** 对标子对象(批4:/benchmark 端点 404 → 对标 ← backtest.benchmark;本次样本空 → 降级)。
 * FE-QA-BENCHNAME(Codex 真核):真后端 = {ts_code:"000300.SH", equity, summary}、无 name——基准身份在 ts_code,类型化之(前端 indexName 自解人读名)。 */
export const backtestBenchmarkSchema = z
  .object({ name: z.string().nullish(), ts_code: z.string().nullish(), equity: z.array(equityPointSchema).default([]), note: z.string().nullish() })
  .passthrough();
export const backtestSchema = z
  .object({
    metrics: z.array(backtestMetricSchema).default([]),
    equity: z.array(equityPointSchema).default([]),
    summary: backtestSummarySchema.nullish(),
    benchmark: backtestBenchmarkSchema.nullish(),
    available: z.boolean().nullish(),
  })
  .passthrough();
export type Backtest = z.infer<typeof backtestSchema>;

/**
 * FE-F2-PORTFOLIO-TRUTH ①:risk-snapshot 真形(portfolio_risk_service:92 + snapshot_service._summary 读码定形)。
 * ★风险分裁定:后端**无独立数值风险分**——`risk_level` 是三档字符串(HIGH/MEDIUM/LOW)、
 * `confidence_score` 是风险评估的数据置信(0-100·缺因子扣分),仪表诚实标「研判置信度」,禁冒充风险分。
 * 原 riskFactorSchema {name,exposure,benchmark,active} 与 summary.items/score/grade/coverage_note 全为臆造,已删。
 */
export const riskDriverSchema = z
  .object({ type: z.string().nullish(), label: z.string().nullish(), level: z.string().nullish(), message: z.string().nullish() })
  .passthrough();
export const riskFactorSchema = z
  .object({ factor: z.string().nullish(), label: z.string().nullish(), weighted_score: num, coverage_weight: num })
  .passthrough();
export const riskStyleSchema = z
  .object({ style: z.string().nullish(), score: num, description: z.string().nullish(), tilt: z.string().nullish() })
  .passthrough();
export const riskSummarySchema = z
  .object({
    position_count: z.number().nullish(),
    risk_level: z.string().nullish(),
    confidence_score: num,
    risk_drivers: z.array(riskDriverSchema).default([]),
    target_equity_exposure: num,
    suggested_cash_ratio: num,
    worst_stress_scenario: z.string().nullish(),
    worst_stress_loss_pct: num,
  })
  .passthrough();
export const riskExposureBlockSchema = z
  .object({ factor_exposure: z.array(riskFactorSchema).default([]), style_exposure: z.array(riskStyleSchema).default([]) })
  .passthrough();
export const riskSnapshotSchema = z
  .object({
    generated_at: z.string().nullish(),
    realtime: z.boolean().nullish(),
    account_id: z.union([z.number(), z.string()]).nullish(),
    portfolio_id: z.union([z.number(), z.string()]).nullish(),
    latest_trade_date: z.string().nullish(),
    summary: riskSummarySchema.nullish(),
    risk_exposure: riskExposureBlockSchema.nullish(),
    position_suggestions: z.unknown().nullish(),
    snapshot: z.unknown().nullish(),
  })
  .passthrough();
export type RiskSnapshot = z.infer<typeof riskSnapshotSchema>;

const attributionMetricSchema = z.number().finite().nullable();
const attributionDateSchema = z.iso.date();
const attributionWindowSchema = z.string().refine((value) => {
  const dates = value.split(" ~ ");
  return dates.length === 2
    && dates.every((date) => attributionDateSchema.safeParse(date).success)
    && dates[0] <= dates[1];
}, "归因窗口必须为有效的 YYYY-MM-DD ~ YYYY-MM-DD 日期范围");

/** FE-HANDOFF-029:现役 PIT 归因；contribution 已为 percent，linking 当前不产 t-stat。 */
export const attrFactorSchema = z
  .object({ name: z.string(), contribution: z.number().finite(), t_stat: z.null() })
  .passthrough();
export const attributionSchema = z
  .object({
    factors: z.array(attrFactorSchema),
    specific_return: attributionMetricSchema,
    total_excess: attributionMetricSchema,
    residual: attributionMetricSchema,
    window: attributionWindowSchema.nullable(),
    available: z.boolean(),
    note: z.string().min(1),
  })
  .superRefine((value, ctx) => {
    if (value.available) return;
    if (value.factors.length > 0
      || value.specific_return !== null
      || value.total_excess !== null
      || value.residual !== null
      || value.window !== null) {
      ctx.addIssue({ code: "custom", message: "available=false 时归因数据必须保持全空" });
    }
  })
  .passthrough();
export type Attribution = z.infer<typeof attributionSchema>;

/** 调仓建议(`rebalance` + `tcaRows` + `capacityInfo` + `activeExposure`)。 */
export const rebalanceRowSchema = z
  .object({ ts_code: z.string().nullish(), stock_name: z.string().nullish(), current_weight: num, target_weight: num, diff: num, action: z.string().nullish(), note: z.string().nullish() })
  .passthrough();
export const tcaRowSchema = z.object({ label: z.string().nullish(), value: num, unit: z.string().nullish() }).passthrough();
export const rebalanceSchema = z
  .object({
    rows: z.array(rebalanceRowSchema).default([]),
    tca: z.array(tcaRowSchema).default([]),
    capacity: z.object({ capacity_mv: num, days_to_build: num, note: z.string().nullish() }).nullish(),
    active_exposure: z.array(activeExposureSchema).default([]),
    available: z.boolean().nullish(),
    // FE-CONSUME-056(K-10 additive):AUM 缺失诚实降级——degraded=true 时 degrade_reasons 固定含
    // 「AUM 不可得」,TCA/容量不造值(空数组/null);nullish 兼容 Phase 上线前后。
    degraded: z.boolean().nullish(),
    degrade_reasons: z.array(z.string()).nullish(),
  })
  .passthrough();
export type Rebalance = z.infer<typeof rebalanceSchema>;

/**
 * FE-CONSUME-001 c:组合估值分位(`GET /analytics/portfolio/valuation-percentile?account_id=` · FE-HANDOFF-036 #3)。
 * Σ权重×个股 pe/pb/ps/dv 分位(0-100)+ coverage(ratio 0-1·基于市值)/coverage_by_metric(缺数据股剔除重归一)。
 */
/** 覆盖率:批1-fix 教训——真后端 coverage 可能是 ratio 数字或对象 {covered,total} → **容错 union**,别让一处误判崩整个 parse。 */
export const coverageSchema = z.union([num, z.object({ covered: num, total: num }).passthrough()]).nullable().optional();
export const portfolioValuationPercentileSchema = z
  .object({
    account_id: z.union([z.number(), z.string()]).nullish(),
    // FE-F2-PORTFOLIO-TRUTH ②:真键 portfolio_percentiles(analytics_service:251·原 percentiles 为臆造死键恒 undefined);
    // ★真单位 0-1 小数(round 4·Σ权重×个股分位·缺数据股剔除重归一),渲染 ×100 显示为 %。
    portfolio_percentiles: z.object({ pe_ttm: num, pb: num, ps_ttm: num, dv_ttm: num }).partial().passthrough().nullish(),
    window_days: z.number().nullish(),
    holdings: z.number().nullish(),
    covered_holdings: z.number().nullish(),
    coverage: coverageSchema,
    coverage_by_metric: z.record(z.string(), z.unknown()).nullish(),
    samples: z.number().nullish(),
    latest_trade_date: z.string().nullish(),
  })
  .passthrough();
export type PortfolioValuationPercentile = z.infer<typeof portfolioValuationPercentileSchema>;
