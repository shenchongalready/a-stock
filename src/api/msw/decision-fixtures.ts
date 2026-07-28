/** 决策中心 P2-4 契约 mock(journal/alerts/bias/shadow/confirm;待 CONTRACT-SYNC 校准)。 */

/** FE-HANDOFF-032:{summary, by_symbol, recent}(非 rows)。 */
// K-32:total_realized_pnl 是仅 FILLED 的后端真聚合；保留 avg_realized_pnl，不从 recent 反推。
export const decisionJournalFixture = {
  summary: { total_plans: 4, filled_plans: 4, profitable_filled_plans: 2, avg_realized_pnl: 2605, total_realized_pnl: 10420, advice_win_rate: 50.0, adoption_rate: 75.0 },
  by_symbol: [
    { ts_code: "600519.SH", stock_name: "贵州茅台", count: 1, win_rate: 100, realized_pnl: 4820 },
    { ts_code: "601127.SH", stock_name: "赛力斯", count: 1, win_rate: 100, realized_pnl: 7260 },
    { ts_code: "300750.SZ", stock_name: "宁德时代", count: 1, win_rate: 0, realized_pnl: -1340 },
  ],
  recent: [
    { id: 1, date: "2026-06-20", ts_code: "600519.SH", stock_name: "贵州茅台", direction: "买入", plan_price: 1650, realized_pnl: 4820, realized_pnl_ratio: 0.021, status: "FILLED" },
    { id: 2, date: "2026-06-18", ts_code: "300750.SZ", stock_name: "宁德时代", direction: "卖出", plan_price: 205, realized_pnl: -1340, realized_pnl_ratio: -0.034, status: "FILLED" },
    { id: 3, date: "2026-06-12", ts_code: "002594.SZ", stock_name: "比亚迪", direction: "买入", plan_price: 248, realized_pnl: -320, realized_pnl_ratio: -0.005, status: "FILLED" },
    { id: 4, date: "2026-06-05", ts_code: "601127.SH", stock_name: "赛力斯", direction: "买入", plan_price: 88, realized_pnl: 7260, realized_pnl_ratio: 0.146, status: "FILLED" },
  ],
};

/** K-32:legacy 距离逐值保留；新字段明确量纲，UI 只消费 last_distance/unit。 */
export const alertRulesFixture = [
  { id: 1, ts_code: "600519.SH", stock_name: "贵州茅台", rule_type: "PRICE_REACH_BUY", comparator: "LTE", threshold_value: 1685, status: "ACTIVE", cooldown_seconds: 3600, valid_until: null, last_eval_price: 1724.5, last_distance: 0.0234, last_distance_unit: "relative_ratio", last_distance_pct: 0.0234, evaluation_status: "WIRED" },
  { id: 2, ts_code: "601012.SH", stock_name: "隆基绿能", rule_type: "DROP_BELOW_COST_PCT", comparator: "LT", threshold_value: 0.08, status: "TRIGGERED", cooldown_seconds: 3600, valid_until: null, last_eval_price: 18.42, last_distance: -0.0043, last_distance_unit: "ratio_delta", last_distance_pct: -0.0043, evaluation_status: "WIRED" },
  { id: 3, ts_code: "300750.SZ", stock_name: "宁德时代", rule_type: "VALUATION_LOW_PCTL", comparator: "LTE", threshold_value: 20, status: "ACTIVE", cooldown_seconds: 7200, valid_until: "2026-12-31", last_eval_price: 191.2, last_distance: 3, last_distance_unit: "percentile_delta", last_distance_pct: 3, evaluation_status: "WIRED" },
  { id: 4, ts_code: "688256.SH", stock_name: "寒武纪", rule_type: "MAJOR_NEGATIVE_EVENT", comparator: "GTE", threshold_value: 70, status: "ACTIVE", cooldown_seconds: 3600, valid_until: null, last_eval_price: null, last_distance: null, last_distance_unit: "score_delta", last_distance_pct: null, evaluation_status: "WIRED" },
];
export const alertRulePageFixture = {
  rows: alertRulesFixture,
  total: alertRulesFixture.length,
  limit: 50,
  offset: 0,
  price_basis: "INTRADAY_1M",
};

// 批7 Codex 核真 shape:profile object + biases[](与 tasks result 一致)。
export const biasAnalysisFixture = {
  llm_used: false,
  source: "broker_flow_rules",
  profile: { win_rate: 54.2, profit_loss_ratio: 1.8, avg_holding_days: 6.3, trade_frequency: 1.6 },
  biases: [
    { type: "处置效应", severity: "高", score: 78, evidence: "盈利单平均持有 3.1 天、亏损单 11.4 天——过早止盈、过晚止损。", metrics: { loss_hold_ratio: 3.7 } },
    { type: "追涨", severity: "中", score: 52, evidence: "37% 买入发生在标的 5 日涨幅 > 8% 之后。", metrics: { chase_ratio: 0.37 } },
    { type: "过度交易", severity: "中", score: 48, evidence: "日均 1.6 笔,换手率 312% 显著高于同类。", metrics: { turnover: 3.12 } },
  ],
};
export const biasTaskRunningFixture = {
  id: 4,
  task_type: "trade_journal.analyze",
  status: "running",
  current_stage: "analyze trades",
  progress_current: 1,
  progress_total: 2,
  error_summary: null,
  result: null,
};
export const biasTaskDoneFixture = {
  ...biasTaskRunningFixture,
  status: "succeeded",
  current_stage: "done",
  progress_current: 2,
  result: biasAnalysisFixture,
};

/** MSW-MIRROR ⑧真 shape(GET /shadow-account/{id}·2026-07-14 dump):rules 结构化(type/params/metrics/sources)、
 * inferred_strategy 带 template/market_scope/params/provenance、**actual_vs_shadow 收益全 ratio**
 * (旧 percent-like 3.4/54.2 为单位臆造·真三键无 max_drawdown)、顶层 id/import_batch_id/audit_id/status。 */
export const shadowAccountFixture = {
  id: 5,
  import_batch_id: 12,
  inferred_strategy: {
    name: "双均线顺势",
    summary: "从成交流水反推:MA5/MA20 金叉入场、死叉离场,偏好高流动性蓝筹。",
    template: "ma_cross",
    market_scope: "A股",
    params: { fast: 5, slow: 20, ts_codes: ["600519.SH", "300750.SZ"], max_symbols: 20, initial_capital: 1000000 },
    rules: [
      { type: "ma_cross", params: { fast: 5, slow: 20 }, confidence: 0.81, status: "CONFIRMED", evidence: "24 笔交易中 19 笔发生在金叉后 3 日内", metrics: { roundtrips: 24, avg_holding_days: 11.5 }, sources: [{ row_number: 3 }, { row_number: 8 }] },
      { type: "momentum_add", params: { fast: 5, slow: 20 }, confidence: 0.55, status: "TENTATIVE", evidence: "加仓多发生在 20 日线上方", metrics: { roundtrips: 9, avg_holding_days: 6.2 }, sources: [{ row_number: 15 }] },
    ],
    confidence: 0.71,
    provenance: { query_version: "v3", source: "trade_import", llm_used: true, template_policy: "prefer_template" },
  },
  shadow_backtest_run_id: "run-2026q2",
  actual_vs_shadow: {
    total_return: { actual: 0.034, shadow: 0.067, delta: -0.033 },
    sharpe: { actual: 1.12, shadow: 1.58, delta: -0.46 },
    win_rate: { actual: 0.542, shadow: 0.61, delta: -0.068 },
  },
  audit_id: "audit-889",
  status: "done",
  generated_at: "2026-07-14T10:00:00+08:00",
};

/** MSW-MIRROR-R2 ③:shadow 分析异步 task 流镜像(POST 返 {task,dispatch} 同 bench 型;/tasks/{id} 两拍:running→succeeded+result.shadow_account_id)。 */
export const shadowAnalyzeDispatchFixture = {
  task: { id: 5001, task_type: "shadow_account.analyze", queue_name: "default", status: "queued", progress_current: 0, progress_total: null, retry_count: 0, created_at: "2026-07-14T15:00:00+08:00" },
  dispatch: null,
};
export const shadowTaskRunningFixture = {
  id: 5001, task_type: "shadow_account.analyze", status: "running", current_stage: "shadow backtest", progress_current: 2, progress_total: 4, error_summary: null, result: null,
};
export const shadowTaskDoneFixture = {
  id: 5001, task_type: "shadow_account.analyze", status: "succeeded", current_stage: "done", progress_current: 4, progress_total: 4, error_summary: null,
  result: { shadow_account_id: 5, import_batch_id: 12, backtest_run_id: "run-2026q2" },
};
export const shadowTaskFailedFixture = {
  id: 5001, task_type: "shadow_account.analyze", status: "failed", current_stage: "parse trades",
  progress_current: 1, progress_total: 4, error_summary: "流水缺少可识别的成交记录", result: null,
};
export const shadowAnalyzeBadFileFixture = { detail: "流水文件格式无法识别" };
export const shadowAnalyzeTooLargeFixture = { detail: "上传文件超过服务端 20MB 限制" };

// K-6 确认执行·仅模拟(CONTRACT-FINAL K-6 四组响应;两态样本:ok 全 pass / warn 带 warn check + preview 局部 null 示范「—」兜底)。
export const confirmSimulateOkFixture = {
  simulated: true,
  verdict: "ok",
  checks: [
    { key: "plan_completeness", label: "计划完整性", status: "pass", message: "委托价/止损/目标齐全,方向明确" },
    { key: "symbol_tradable", label: "标的可交易", status: "pass", message: "非停牌/ST/次新,流动性正常" },
    { key: "price_sanity", label: "价格合理性", status: "pass", message: "委托价偏离现价 0.8%,止损<委托<目标" },
  ],
  context: { ts_code: "600519.SH", name: "贵州茅台", last_price: 1724.5, pct_chg: 2.65 },
  preview: {
    est_qty: 100, est_cost: 172450, est_fees: 96.5,
    position_impact: { before_weight: 0.12, after_weight: 0.26, cash_used: 172546.5 },
    risk_reward: { potential_gain: 15550, potential_loss: 7450, rr_ratio: 2.09 },
  },
};
export const confirmSimulateWarnFixture = {
  simulated: true,
  verdict: "warn",
  checks: [
    { key: "plan_completeness", label: "计划完整性", status: "pass", message: "字段齐全" },
    { key: "price_sanity", label: "价格合理性", status: "warn", message: "委托价偏离现价 6.2%,超 5% 提醒线" },
  ],
  context: { ts_code: "300750.SZ", name: "宁德时代", last_price: 191.2, pct_chg: -3.43 },
  // 弱约束示范:费率模型缺 → est_fees null;risk_reward 缺 target → null(前端渲「—」)。
  preview: { est_qty: 500, est_cost: 95600, est_fees: null, position_impact: { before_weight: 0.05, after_weight: 0.11, cash_used: 95600 }, risk_reward: null },
};
