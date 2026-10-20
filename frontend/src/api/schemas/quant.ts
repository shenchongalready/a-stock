import { z } from "zod";

/** 量化因子目录 + 回测(契约 Part B quant)。GET /quant/factors / /quant/backtest/runs/{id}。 */

export const quantFactorDefinitionSchema = z.object({
  id: z.string(),
  nickname: z.string().nullish(),
  zoo: z.string(),
  formula: z.string().nullish(),
  theme: z.array(z.string()).nullish(),
  columns_required: z.array(z.string()).nullish(),
  extras_required: z.array(z.string()).nullish(),
  requires_sector: z.boolean().nullish(),
  universe: z.array(z.string()).nullish(),
  frequency: z.array(z.string()).nullish(),
  decay_horizon: z.number().nullish(),
  min_warmup_bars: z.number().nullish(),
  guard_status: z.string().nullish(),
  license: z.string().nullish(),
  citation: z.string().nullish(),
  // IC/IR/胜率:bench 异步算出(catalog 可能内联,缺则 — 待 v2 CONTRACT-SYNC)。
  ic: z.coerce.number().finite().nullish(),
  rank_ic: z.coerce.number().finite().nullish(),
  ir: z.coerce.number().finite().nullish(),
  win_rate: z.coerce.number().finite().nullish(),
  // FE-CONSUME-001 g:catalog 已内联 IC(BE-013 ⑮·滚动前瞻验证非实时·数据 8089 行)。mean_rank_ic 量纲=原始小数(plain)、positive_rank_ic_ratio=ratio 0-1。
  mean_rank_ic: z.coerce.number().finite().nullish(),
  positive_rank_ic_ratio: z.coerce.number().finite().nullish(),
  ic_as_of: z.string().nullish(),
  ic_horizon_days: z.number().nullish(),
  ic_available: z.boolean().nullish(),
});
export type QuantFactorDefinition = z.infer<typeof quantFactorDefinitionSchema>;

/** 因子 IC 时序点(icChart;`/quant/factors/bench` 异步,容错)。 */
export const factorIcPointSchema = z.object({ date: z.string(), ic: z.coerce.number().finite().nullish() }).passthrough();
export const factorIcSeriesSchema = z
  .object({ factor: z.string().nullish(), points: z.array(factorIcPointSchema).default([]), available: z.boolean().nullish() })
  .passthrough();
export type FactorIcSeries = z.infer<typeof factorIcSeriesSchema>;

/**
 * FE-FIX-002:`POST /quant/factors/bench` 是**异步 task**(Codex 真环境探针锁定,client 已解包 `{success,data}`)。
 * dispatch 响应(解包后):`task.id`(= `dispatch.task_id`)+ 初始 `status:"queued"`——非同步 result。
 */
export const benchDispatchSchema = z
  .object({
    task: z.object({ id: z.union([z.string(), z.number()]).nullish() }).passthrough().nullish(),
    dispatch: z.object({ task_id: z.union([z.string(), z.number()]).nullish() }).passthrough().nullish(),
    status: z.string().nullish(),
  })
  .passthrough();
export type BenchDispatch = z.infer<typeof benchDispatchSchema>;

/**
 * 轮询 `GET /tasks/{id}`(解包后):`status` + `result.factors[].ic_series[]{date,ic}`(按 factor_id 取对应项/单因子取 [0])。
 * FE-CONSUME-001 g(并 FE-FIX-003):factor 项含有效性统计 `ic_mean/rank_ic_mean/ir/win_rate/top_bottom_spread/sample_size`(**BE-HANDOFF-007 已返**);
 * 保留 nullish 容错(旧后端缺则底部四格诚实 —)。ic_mean 量纲=原始小数(plain)、win_rate=ratio。
 */
export const benchTaskFactorSchema = z
  .object({
    factor_id: z.string().nullish(),
    ic_series: z.array(factorIcPointSchema).default([]),
    ic_mean: z.coerce.number().finite().nullish(),
    rank_ic_mean: z.coerce.number().finite().nullish(),
    ir: z.coerce.number().finite().nullish(),
    win_rate: z.coerce.number().finite().nullish(),
    top_bottom_spread: z.coerce.number().finite().nullish(),
    sample_size: z.number().nullish(),
    window: z.union([z.string(), z.number()]).nullish(),
  })
  .passthrough();
export const benchTaskSchema = z
  .object({
    status: z.string().nullish(),
    result: z.object({ factors: z.array(benchTaskFactorSchema).default([]) }).passthrough().nullish(),
  })
  .passthrough();
export type BenchTask = z.infer<typeof benchTaskSchema>;

/** 回测 runs 列表项(选最近一次展示三重验证)。 */
export const quantBacktestRunSummarySchema = z
  .object({ id: z.union([z.string(), z.number()]), name: z.string().nullish(), status: z.string().nullish(), created_at: z.string().nullish() })
  .passthrough();
export type QuantBacktestRunSummary = z.infer<typeof quantBacktestRunSummarySchema>;

/**
 * FE-CONSUME-001 a:回测历史列表行(`GET /quant/backtest/runs?...` · FE-HANDOFF-036 #1)。
 * 量纲(按回测详情既有约定):total_return/annual_return/max_drawdown/win_rate = ratio(0.0x);sharpe/final_equity = plain。
 */
export const backtestRunRowSchema = z
  .object({
    run_id: z.union([z.string(), z.number()]).nullish(),
    run_at: z.string().nullish(),
    ts_code: z.string().nullish(),
    strategy: z.string().nullish(),
    params: z.record(z.string(), z.unknown()).nullish(),
    start_date: z.string().nullish(),
    end_date: z.string().nullish(),
    samples: z.number().nullish(),
    trades: z.number().nullish(),
    win_rate: z.coerce.number().finite().nullish(),
    total_return: z.coerce.number().finite().nullish(),
    annual_return: z.coerce.number().finite().nullish(),
    max_drawdown: z.coerce.number().finite().nullish(),
    sharpe: z.coerce.number().finite().nullish(),
    final_equity: z.coerce.number().finite().nullish(),
  })
  .passthrough();
export type BacktestRunRow = z.infer<typeof backtestRunRowSchema>;
export const backtestRunsListSchema = z
  .object({
    rows: z.array(backtestRunRowSchema).default([]),
    total: z.number().default(0),
    limit: z.number().default(0),
    offset: z.number().default(0),
  })
  .passthrough();
export type BacktestRunsList = z.infer<typeof backtestRunsListSchema>;

/** POST /quant/backtest/runs(QuantBacktestRunRequest):ts_codes 是唯一无默认承重字段。 */
export const backtestCreateSchema = z
  .object({
    strategy: z.literal("ma_cross_long_only"),
    ts_codes: z.array(z.string().min(1)).min(1).max(200),
    start_date: z.string().optional(),
    end_date: z.string().optional(),
    params: z.record(z.string(), z.unknown()).optional(),
    initial_capital: z.number().min(1000).optional(),
    seed: z.number().int().min(0).max(2_147_483_647).optional(),
    validation: z.record(z.string(), z.unknown()).optional(),
    max_symbols: z.number().int().min(1).max(200).optional(),
    account_id: z.number().int().optional(),
    idempotency_key: z.string().optional(),
    dispatch: z.boolean().optional(),
    timeout_seconds: z.number().int().min(60).max(86_400).optional(),
  })
  .passthrough();
export type BacktestCreate = z.infer<typeof backtestCreateSchema>;

export const quantFactorCatalogSchema = z.object({
  rows: z.array(quantFactorDefinitionSchema).default([]),
  total: z.number().default(0),
  limit: z.number().default(0),
  offset: z.number().default(0),
  counts: z.record(z.string(), z.number()).nullish(),
  query_version: z.string().nullish(),
});
export type QuantFactorCatalog = z.infer<typeof quantFactorCatalogSchema>;

/** 回测查询(嵌套大;关键子结构 typed,其余宽松保留)。 */
const equityPointSchema = z.object({
  date: z.string(),
  equity: z.number().nullish(),
  drawdown: z.number().nullish(),
});

/** 真响应:walk_forward.windows[].window 是从 1 起的窗口序号(number)，禁止 coercion。 */
const walkForwardWindowSchema = z
  .object({
    idx: z.union([z.string(), z.number()]).nullish(),
    window: z.number().int().positive(),
    return: z.number().nullish(),
    sharpe: z.number().nullish(),
    win_rate: z.number().nullish(),
    max_dd: z.number().nullish(),
  })
  .passthrough();
const walkForwardSchema = z
  .object({
    windows: z.array(walkForwardWindowSchema).default([]),
    consistency_rate: z.number().nullish(),
    consistency: z.number().nullish(),
    oos_sharpe: z.number().nullish(),
  });
/** Bootstrap 夏普置信区间(标量区间,非逐日带 → 不足以画阴影带,只作 CI 卡)。 */
const sharpeCiSchema = z.object({ lower: z.number().nullish(), mean: z.number().nullish(), upper: z.number().nullish() }).passthrough();

/** response_models.QuantBacktestRun:详情承重数据位于 lookup.run,不是 lookup 顶层。 */
export const quantBacktestRunSchema = z
  .object({
    ok: z.boolean().nullish(),
    run_id: z.union([z.string(), z.number()]).nullish(),
    backtest_run_id: z.union([z.string(), z.number()]).nullish(),
    strategy: z.string().nullish(),
    params: z.record(z.string(), z.unknown()).nullish(),
    summary: z.record(z.string(), z.unknown()).nullish(),
    status: z.string().nullish(),
    equity_curve: z.array(equityPointSchema).default([]),
    equity: z.array(equityPointSchema).default([]),
    // run 绩效标量。
    win_rate: z.number().nullish(),
    total_return: z.number().nullish(),
    annual_return: z.number().nullish(),
    max_drawdown: z.number().nullish(),
    sharpe: z.number().nullish(),
    final_equity: z.number().nullish(),
    monte_carlo: z.record(z.string(), z.unknown()).nullish(),
    bootstrap_sharpe_ci: sharpeCiSchema.nullish(),
    sharpe_ci: sharpeCiSchema.nullish(),
    walk_forward: walkForwardSchema.nullish(),
    run_card: z.record(z.string(), z.unknown()).nullish(),
    // 持久化详情真值是成交笔数(number);旧即时结果可能带成交明细数组,两形均容错。
    trades: z.union([z.number(), z.array(z.record(z.string(), z.unknown()))]).nullish(),
  })
  .passthrough();

/**
 * GET /quant/backtest/runs/{id}:进行中={kind:"task",task};完成={kind:"backtest_run",run:{...}}。
 * transform 只为兼容既有 Lab/Shadow 平铺消费者;边界仍严格从嵌套 run 取值,fixture 亦只镜像真嵌套形。
 */
export const quantBacktestRunLookupSchema = z
  .object({
    kind: z.string().nullish(),
    run: quantBacktestRunSchema.nullish(),
    task: z.record(z.string(), z.unknown()).nullish(),
  })
  .passthrough()
  .transform((lookup) => {
    const run = lookup.run;
    return {
      ...lookup,
      identifier: run?.run_id ?? run?.backtest_run_id ?? null,
      status: run?.status ?? null,
      equity_curve: run?.equity_curve ?? [],
      equity: run?.equity ?? [],
      win_rate: run?.win_rate ?? null,
      total_return: run?.total_return ?? null,
      annual_return: run?.annual_return ?? null,
      max_drawdown: run?.max_drawdown ?? null,
      sharpe: run?.sharpe ?? null,
      final_equity: run?.final_equity ?? null,
      monte_carlo: run?.monte_carlo ?? null,
      bootstrap_sharpe_ci: run?.bootstrap_sharpe_ci ?? null,
      sharpe_ci: run?.sharpe_ci ?? null,
      walk_forward: run?.walk_forward ?? null,
      run_card: run?.run_card ?? null,
      trades: Array.isArray(run?.trades) ? run.trades : null,
    };
  });
export type QuantBacktestRunLookup = z.infer<typeof quantBacktestRunLookupSchema>;
