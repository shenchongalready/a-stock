/** 研究中心 P2-6 批 A MSW(tasks + 富化 reports/recs 列表;待 v2 CONTRACT-SYNC)。 */
import { reportDetailFixture, reportRowFixture, recommendationRowFixture } from "./fixtures";

/** 研报库列表(spread 现有 fixture 保证合 reportRowSchema)。 */
export const reportsListFixture = [
  reportRowFixture,
  // FE-6:盘前简报无标的(真后端 subject_ts_code=null)——今日「最近 AI 研报」此类行落研报库档案、有标的行落个股。
  { ...reportRowFixture, id: 2, report_type: "premarket_brief", title: "盘前简报 · 2026-06-25", status: "done", subject_ts_code: null },
  { ...reportRowFixture, id: 3, report_type: "event_report", title: "国产 AI 算力扩产链 · 事件研报", status: "running" },
];

/** CONTRACT-FINAL K-14:opt-in 真形仅首行附 initial_detail，后续行字段零变化。 */
export const reportsWithFirstDetailFixture = reportsListFixture.map((row, index) =>
  index === 0 ? { ...row, initial_detail: reportDetailFixture } : row,
);

/** 建议追踪列表。 */
export const recsListFixture = [
  recommendationRowFixture,
  { ...recommendationRowFixture, id: 2, ts_code: "300750.SZ", action: "SELL", status: "SUCCESS", reference_price: 205, actual_return: -0.034, evaluated_at: "2026-06-23" },
  { ...recommendationRowFixture, id: 3, ts_code: "601127.SH", action: "BUY", status: "SUCCESS", reference_price: 88, actual_return: 0.146, evaluated_at: "2026-06-22" },
  { ...recommendationRowFixture, id: 4, ts_code: "000333.SZ", action: "WATCH", status: "OPEN", reference_price: 61.2, actual_return: null },
];

export const recommendationStatsFixture = {
  total_evaluated: 24,
  success: 14,
  failed: 10,
  evaluated: 24,
  win_rate: 0.583,
  avg_return: 0.041,
};

/** 研究运行任务(AgentRunTimeline);FE-HANDOFF-032:current_stage/progress_current/progress_total。 */
export const researchTasksFixture = [
  { id: 1, task_type: "stock_analysis", status: "运行中", current_stage: "证据聚合 → 估值锚定", progress_current: 5, progress_total: 8 },
  { id: 2, task_type: "premarket_brief", status: "完成", current_stage: "已生成", progress_current: 8, progress_total: 8 },
  { id: 3, task_type: "event_report", status: "排队", current_stage: "等待资源", progress_current: 0, progress_total: 8 },
  // 批7 Codex 核真 shape:result.profile 是 object、biases[](score,无 confidence)→ 决策页偏差渲染。
  {
    id: 4, task_type: "trade_journal_bias", status: "完成", current_stage: "偏差归纳完成", progress_current: 6, progress_total: 6,
    result: {
      llm_used: false,
      profile: { win_rate: 54.2, profit_loss_ratio: 1.8, avg_holding_days: 6.3, trade_frequency: 1.6 },
      biases: [
        { type: "处置效应", severity: "高", score: 78, evidence: "盈利单平均持有 3.1 天、亏损单 11.4 天——过早止盈、过晚止损。", metrics: { loss_hold_ratio: 3.7 } },
        { type: "追涨", severity: "中", score: 52, evidence: "37% 买入发生在标的 5 日涨幅 > 8% 之后。", metrics: { chase_ratio: 0.37 } },
        { type: "过度交易", severity: "中", score: 48, evidence: "日均 1.6 笔,换手率 312% 显著高于同类。", metrics: { turnover: 3.12 } },
      ],
    },
  },
  // follow-up:failed task 带长 traceback(镜像真环境 event.postmarket_pipeline / market.research_snapshot_pipeline)→ 验截断+折叠、不爆屏。
  {
    id: 5, task_type: "event.postmarket_pipeline", status: "失败", current_stage: "盘后管线异常", progress_current: 2, progress_total: 8,
    error_summary:
      "Traceback (most recent call last):\n  File \"/app/pipelines/postmarket.py\", line 214, in run\n    ctx = await build_context(trade_date)\n  File \"/app/services/context.py\", line 88, in build_context\n    snap = load_snapshot(ts_code)\n  File \"/app/data/snapshots.py\", line 51, in load_snapshot\n    raise ValueError(f\"no factor snapshot for {ts_code} @ {trade_date}\")\nValueError: no factor snapshot for 600519.SH @ 2026-06-30",
  },
];

/* ── 批 B 富化 fixtures ── */

// 批8 Codex 核:因子结论 item{factor/samples/mean_rank_ic/positive_rank_ic_ratio/mean_spread/effectiveness/warning} —— **无 win_rate**(那是 event 结论的字段)。
export const factorConclusionsFixture = {
  horizon_days: 5,
  window_days: 60,
  items: [
    { factor: "mom_20", label: "20 日动量", effectiveness: "有效", mean_rank_ic: 0.043, positive_rank_ic_ratio: 0.61, samples: 240 },
    { factor: "value_pe", label: "估值(PE 倒数)", effectiveness: "有效", mean_rank_ic: 0.031, positive_rank_ic_ratio: 0.57, samples: 240 },
    { factor: "size_ln", label: "市值(对数)", effectiveness: "弱", mean_rank_ic: -0.018, positive_rank_ic_ratio: 0.44, samples: 240 },
    { factor: "vol_60", label: "60 日波动", effectiveness: "无效", mean_rank_ic: 0.004, positive_rank_ic_ratio: 0.5, samples: 240 },
  ],
  strong_factors: [],
  weak_factors: [],
  errors: [],
};

export const eventConclusionsFixture = {
  days: 5,
  samples: 1820,
  source_conclusions: [],
  event_type_conclusions: [
    { key: "dividend", label: "高分红", win_rate: 0.62, samples: 142, avg_t5_return_pct: 2.1 },
    { key: "buyback", label: "回购", win_rate: 0.58, samples: 96, avg_t5_return_pct: 1.4 },
    { key: "guidance_up", label: "业绩上修", win_rate: 0.67, samples: 78, avg_t5_return_pct: 3.6 },
    { key: "guidance_down", label: "业绩下修", win_rate: 0.34, samples: 64, avg_t5_return_pct: -2.8 },
  ],
  highlights: {},
};

// FE-F4-ZOO-CATALOG-COMPLETE:真目录是 452，不是 Phase-3 IC 目标集 78。
// 共享 MSW 只保留已确认的真实锚行；total/counts 仍镜像真端点，并由 rows<total 诚实触发部分加载态。
export const quantFactorsFixture = {
  rows: [
    { id: "academic_cma", zoo: "academic" },
    { id: "alpha101_050", zoo: "alpha101", nickname: "Alpha#050", mean_rank_ic: null, positive_rank_ic_ratio: null, ic_as_of: "2026-07-17", ic_horizon_days: 20, ic_available: true },
    { id: "alpha101_032", zoo: "alpha101", nickname: "Alpha#032", mean_rank_ic: null, positive_rank_ic_ratio: null, ic_as_of: "2026-07-17", ic_horizon_days: 20, ic_available: true },
    { id: "alpha101_078", zoo: "alpha101", nickname: "Alpha#078", mean_rank_ic: -0.0478, positive_rank_ic_ratio: null, ic_as_of: "2026-07-17", ic_horizon_days: 20, ic_available: true },
    { id: "alpha101_097", zoo: "alpha101", nickname: "Alpha#097", mean_rank_ic: null, positive_rank_ic_ratio: null, ic_available: false },
    { id: "gtja191_016", zoo: "gtja191", nickname: "GTJA#016", mean_rank_ic: 0.048226, positive_rank_ic_ratio: 0.7578, ic_as_of: "2026-07-17", ic_horizon_days: 20, ic_available: true },
    { id: "gtja191_138", zoo: "gtja191", nickname: "GTJA#138", mean_rank_ic: -0.063415, positive_rank_ic_ratio: 0.3906, ic_as_of: "2026-07-17", ic_horizon_days: 20, ic_available: true },
    { id: "gtja191_179", zoo: "gtja191", nickname: "GTJA#179", mean_rank_ic: -0.0503, positive_rank_ic_ratio: null, ic_as_of: "2026-07-17", ic_horizon_days: 20, ic_available: true },
    { id: "qlib158_wvma60", zoo: "qlib158" },
  ],
  total: 452,
  limit: 500,
  offset: 0,
  counts: { academic: 6, alpha101: 101, gtja191: 191, qlib158: 154 },
  query_version: "alpha_zoo_v2_unitfix",
};

/** 056 ⑪:Phase 3 前旧版本态(供「非 unitfix 不渲 provenance 徽标」测试;旧 v2 值不可与新值同列)。 */
export const quantFactorsLegacyQfqFixture = { ...quantFactorsFixture, query_version: "alpha_zoo_v2_qfq" };

const IC_SERIES = [
  { date: "2026-05-26", ic: 0.02 },
  { date: "2026-06-02", ic: 0.051 },
  { date: "2026-06-09", ic: 0.038 },
  { date: "2026-06-16", ic: 0.062 },
  { date: "2026-06-23", ic: 0.044 },
];

// FE-FIX-002:bench 是异步 task。dispatch 返 queued task 信封(client 解包后 = 此裸对象)。
export const benchDispatchFixture = { task: { id: "bench-mom20" }, dispatch: { task_id: "bench-mom20" }, status: "queued" };
export const premarketDispatchFixture = { task: { id: "premarket-20260717" }, dispatch: { task_id: "premarket-20260717" }, status: "queued" };
export const eventReportDispatchFixture = { task: { id: "event-report-20260717" }, dispatch: null, status: "queued" };
export const premarketTaskResultFixture = { id: "premarket-20260717", status: "succeeded", result: { report_id: 21 } };
export const eventReportTaskResultFixture = { id: "event-report-20260717", status: "succeeded", result: { report_id: 22 } };
// 轮询 /tasks/{id} 返 succeeded + result.factors[].ic_series(镜像真契约、验轮询终态)。
// FE-CONSUME-001 g:factor 项有效性统计 ic_mean/rank_ic_mean/ir/win_rate/top_bottom_spread/sample_size(**BE-007 已返**·底部四格全渲)。
export const benchTaskResultFixture = {
  id: "bench-mom20",
  status: "succeeded",
  result: { factors: [{ factor_id: "mom_20", ic_series: IC_SERIES, ic_mean: 0.043, rank_ic_mean: 0.048, ir: 1.35, win_rate: 0.58, top_bottom_spread: 0.021, sample_size: 1240 }] },
};

/** FE-CONSUME-001 a:回测历史列表(仅 completed)。量纲 total_return/win_rate/max_drawdown = ratio。 */
export const backtestRunsListFixture = {
  rows: [
    { run_id: "run-2026q2", run_at: "2026-06-20 22:10", ts_code: null, strategy: "动量+估值 多因子 Q2", start_date: "2026-04-01", end_date: "2026-06-20", samples: 61, trades: 86, win_rate: 0.582, total_return: 0.342, annual_return: 0.198, max_drawdown: -0.146, sharpe: 1.62, final_equity: 1.342 },
    { run_id: "run-2026q1", run_at: "2026-03-31 21:40", ts_code: null, strategy: "全因子基线 Q1", start_date: "2026-01-01", end_date: "2026-03-31", samples: 58, trades: 74, win_rate: 0.53, total_return: 0.121, annual_return: 0.51, max_drawdown: -0.088, sharpe: 1.18, final_equity: 1.121 },
    // QA-N3:镜像真后端 run_id 重复实态(同一回测多次持久化;审计 console-errors.json 坐实 dup key)——防 key 唯一化回归。
    { run_id: "run-2026q1", run_at: "2026-03-31 21:38", ts_code: null, strategy: "全因子基线 Q1", start_date: "2026-01-01", end_date: "2026-03-31", samples: 58, trades: 74, win_rate: 0.53, total_return: 0.119, annual_return: 0.5, max_drawdown: -0.088, sharpe: 1.17, final_equity: 1.119 },
  ],
  total: 3,
  limit: 20,
  offset: 0,
};

export const readinessFixture = {
  target_count: 4,
  targets: ["600519.SH", "300750.SZ", "601012.SH", "688256.SH"],
  repair: false,
  summary: { count: 4, ready: 1, blocked: 2, with_actions: 2, grades: { PENDING: 1, B: 1, C: 1, D: 1 } },
  items: [
    { ts_code: "600519.SH", status: "pending", grade: "PENDING", score: null, can_generate: false, blocking_count: 0, blocking_keys: [], warning_count: 0, warning_keys: [], recommended_action_keys: [], data_quality_summary: { pending_keys: ["factor_snapshot"] } },
    { ts_code: "300750.SZ", status: "ready", grade: "B", score: 0.78, can_generate: true, blocking_count: 0, blocking_keys: [], warning_count: 1, warning_keys: ["missing_factors"], recommended_action_keys: [], data_quality_summary: { ok: 9, warn: 1, fail: 0 } },
    { ts_code: "601012.SH", status: "ready", grade: "C", score: 0.54, can_generate: false, blocking_count: 1, blocking_keys: ["daily_quotes"], warning_count: 0, warning_keys: [], recommended_action_keys: ["sync_daily_quotes"], data_quality_summary: { ok: 8, warn: 0, fail: 1, missing_keys: ["daily_quotes"] } },
    { ts_code: "688256.SH", status: "ready", grade: "D", score: 0.31, can_generate: false, blocking_count: 1, blocking_keys: ["financial_indicators"], warning_count: 0, warning_keys: [], recommended_action_keys: ["sync_financial_indicator"], data_quality_summary: { ok: 8, warn: 0, fail: 1, missing_keys: ["financial_indicators"] } },
  ],
  repaired: [],
};

/** FE-FUNC-AUDIT-003 P1-01:POST 真响应是 task dispatch 信封,不是回测行。 */
export const backtestDispatchFixture = {
  task: { id: 6201, task_type: "quant_backtest_run", status: "queued", progress_current: 0, progress_total: 1, result: null },
  dispatch: null,
};
export const backtestTaskRunningFixture = {
  id: 6201,
  task_type: "quant_backtest_run",
  status: "running",
  progress_current: 0,
  progress_total: 1,
  result: null,
};
export const backtestTaskDoneFixture = {
  id: 6201,
  task_type: "quant_backtest_run",
  status: "succeeded",
  progress_current: 1,
  progress_total: 1,
  result: { run_id: "run-2026q2" },
};

// response_models.QuantBacktestRunLookup 真形:完成数据位于 run,task 与其并列。
export const backtestRunFixture = {
  kind: "backtest_run",
  run: {
    run_id: "run-2026q2",
    run_at: "2026-06-20T22:10:00Z",
    ts_code: "A_SHARE_BASKET",
    strategy: "ma_cross_long_only",
    params: {},
    start_date: "2026-04-01",
    end_date: "2026-06-20",
    samples: 61,
    trades: 86,
    wins: 50,
    win_rate: 0.582,
    total_return: 0.342,
    annual_return: 0.198,
    max_drawdown: -0.146,
    sharpe: 1.62,
    final_equity: 1.342,
    equity_curve: [
      { date: "2026-04-01", equity: 1.0, drawdown: 0 },
      { date: "2026-04-15", equity: 1.032, drawdown: -0.008 },
      { date: "2026-05-01", equity: 1.018, drawdown: -0.041 },
      { date: "2026-05-15", equity: 1.067, drawdown: -0.012 },
      { date: "2026-06-01", equity: 1.091, drawdown: -0.006 },
      { date: "2026-06-20", equity: 1.342, drawdown: -0.003 },
    ],
    bootstrap_sharpe_ci: { lower: 1.21, mean: 1.62, upper: 2.04 },
    walk_forward: {
      consistency_rate: 0.83,
      oos_sharpe: 1.12,
      windows: [
        { idx: 1, window: 1, return: 0.082, sharpe: 1.4, win_rate: 0.58, max_dd: -0.05 },
        { idx: 2, window: 2, return: 0.031, sharpe: 0.9, win_rate: 0.54, max_dd: -0.07 },
        { idx: 3, window: 3, return: -0.024, sharpe: -0.3, win_rate: 0.47, max_dd: -0.11 },
        { idx: 4, window: 4, return: 0.116, sharpe: 2.1, win_rate: 0.63, max_dd: -0.04 },
        { idx: 5, window: 5, return: 0.058, sharpe: 1.2, win_rate: 0.56, max_dd: -0.06 },
        { idx: 6, window: 6, return: 0.04, sharpe: 1.0, win_rate: 0.55, max_dd: -0.05 },
      ],
    },
    monte_carlo: { trials: 5000, p_value: 0.018, percentile: 98.2 },
  },
  task: backtestTaskDoneFixture,
};

// 批8 Codex 核:/analytics/market/regime 返 signals/style_tilts/market_label/market_phase/dynamic_weights;
// **不返 factor_direction**(专用 factor-direction-monitor/latest 为 404)→ 此处不内联 factor_direction(否则=造假),视图走诚实占位。
export const regimeFixture = {
  market_label: "震荡偏多",
  market_phase: "成交温和放量 · 风格向价值切换",
  query_mode: "live",
  confidence: 0.66,
  signals: { 趋势: 0.42, 波动: 0.28, 广度: 0.61, 情绪: 0.55, 流动性: 0.71, 估值: 0.38 },
  style_tilts: ["价值偏多", "成长偏空", "大盘偏多", "小盘偏空"],
  dynamic_weights: { 价值: 0.32, 成长: 0.18, 动量: 0.25, 质量: 0.25 },
};
