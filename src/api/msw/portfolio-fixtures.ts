/** 组合 P2-5 批 A 契约 mock(accounts/positions/ledger/cash/reviews;待 v2 CONTRACT-SYNC)。 */

/** FE-HANDOFF-032 真 shape。 */
export const investmentAccountsFixture = [
  { id: 1, account_name: "主账户", broker_name: "模拟", cash_balance: 128400, total_assets: 1284600, is_default: true },
  { id: 2, account_name: "打新账户", broker_name: "模拟", cash_balance: 40000, total_assets: 286400 },
];

/** FE-AUDIT-007B:GET /investment-accounts 成功但真实零账户,区别于请求失败。 */
export const investmentAccountsEmptyFixture: typeof investmentAccountsFixture = [];

// P2-A:floating_pnl_ratio 真量纲 ratio(0.0645=+6.45%,与 overview 0.0042 一致);weight 保持 percent。
// FE-F4-PRICE-SOURCE(FUNC-004 P1-2):镜像 account_workspace_service:344 真形——
// price_source="realtime"(quote_time=行情时点)/"stored"(行情失败回退 latest_price·quote_time=null)。
export const positionsFixture = [
  { ts_code: "600519.SH", stock_name: "贵州茅台", quantity: 200, avg_cost: 1620, latest_price: 1724.5, market_value: 344900, floating_pnl: 20900, floating_pnl_ratio: 0.0645, weight: 26.8, price_source: "realtime", quote_time: "2026-07-17 10:58:00" },
  { ts_code: "300750.SZ", stock_name: "宁德时代", quantity: 600, avg_cost: 205, latest_price: 191.2, market_value: 114720, floating_pnl: -8280, floating_pnl_ratio: -0.0673, weight: 8.9, price_source: "realtime", quote_time: "2026-07-17 10:58:00" },
  { ts_code: "601012.SH", stock_name: "隆基绿能", quantity: 1200, avg_cost: 22.4, latest_price: 18.42, market_value: 22104, floating_pnl: -4776, floating_pnl_ratio: -0.1777, weight: 1.7, price_source: "realtime", quote_time: "2026-07-17 10:58:00" },
  { ts_code: "000333.SZ", stock_name: "美的集团", quantity: 800, avg_cost: 61.2, latest_price: 64.5, market_value: 51600, floating_pnl: 2640, floating_pnl_ratio: 0.0539, weight: 4.0, price_source: "realtime", quote_time: "2026-07-17 10:58:00" },
];

/** stored 态(行情中断·整批回退存量价):price_source="stored"+quote_time=null,市值/浮盈按存量价计。 */
export const positionsStoredFixture = positionsFixture.map((row) => ({ ...row, price_source: "stored", quote_time: null }));

export const ledgerFixture = [
  { id: 1, trade_date: "2026-06-24", side: "买入", ts_code: "600519.SH", stock_name: "贵州茅台", quantity: 100, price: 1650, amount: 165000 },
  { id: 2, trade_date: "2026-06-20", side: "卖出", ts_code: "300750.SZ", stock_name: "宁德时代", quantity: 200, price: 205, amount: 41000 },
  { id: 3, trade_date: "2026-06-18", side: "买入", ts_code: "000333.SZ", stock_name: "美的集团", quantity: 800, price: 61.2, amount: 48960 },
  { id: 4, trade_date: "2026-06-12", side: "买入", ts_code: "601012.SH", stock_name: "隆基绿能", quantity: 1200, price: 22.4, amount: 26880 },
];

export const cashFlowsFixture = [
  { id: 1, account_id: 1, flow_type: "分红", flow_date: "2026-06-25", amount: 3600, currency: "CNY", ts_code: "600519.SH", note: "贵州茅台 2025 年度分红", source: "manual", status: "confirmed", account_name: "主账户" },
  { id: 2, account_id: 1, flow_type: "手续费", flow_date: "2026-06-24", amount: -49.5, currency: "CNY", ts_code: "600519.SH", note: "买入佣金+过户费", source: "manual", status: "confirmed", account_name: "主账户" },
  { id: 3, account_id: 1, flow_type: "入金", flow_date: "2026-06-20", amount: 50000, currency: "CNY", ts_code: null, note: "银证转入", source: "manual", status: "confirmed", account_name: "主账户" },
  { id: 4, account_id: 1, flow_type: "出金", flow_date: "2026-06-10", amount: -20000, currency: "CNY", ts_code: null, note: "银证转出", source: "manual", status: "confirmed", account_name: "主账户" },
];

export const reviewRowsFixture = [
  {
    id: 1, ts_code: "300750.SZ", stock_name: "宁德时代", side: "卖出", price: 205, quantity: 200, score: 42,
    mistake_tags: "逆势博弈、过晚止损", reason: "短期超跌反弹博弈", confidence_score: 55, emotion_score: 38,
    lesson: "逆势博反弹胜率低,应等右侧确认再进。", next_action: "右侧确认后再介入", llm_summary: "处置效应明显:亏损单持有过久,建议机械止损。",
  },
  {
    id: 2, ts_code: "601127.SH", stock_name: "赛力斯", side: "买入", price: 88, quantity: 500, score: 88,
    mistake_tags: null, reason: "鸿蒙智行交付爬坡 + 产业链共振", confidence_score: 82, emotion_score: 74,
    lesson: "顺势 + 催化明确时敢拿,执行到位。", next_action: "持续跟踪交付数据", llm_summary: "顺势交易典范:催化明确、执行纪律好。",
  },
];

/** K-30 生产 UI 默认 opt-in 分页信封；legacy 数组仅后端兼容，不再供前端 hook。 */
export const reviewsFixture = {
  items: reviewRowsFixture,
  total: reviewRowsFixture.length,
  limit: 50,
  has_more: false,
  next_cursor: null,
};

/* ── 批 B 分析视图 fixtures(MSW 填充;真后端缺 027②③⑤ 时 runtime available:false 降级)。 ── */
/* 注:组合估值复用 fixtures.ts 的 portfolioValuationFixture(已 enrich),此处不重复。 */

// FE-F2-PORTFOLIO-TRUTH ③:真形(workspace:519)——weight/asset_weight 0-1 小数·market_value 真值;
// ★benchmark_weight/active 后端不存在(原臆造已删)。
export const industryExposureFixture = [
  { industry: "食品饮料", market_value: 385000, weight: 0.308, asset_weight: 0.2772 },
  { industry: "电力设备", market_value: 232500, weight: 0.186, asset_weight: 0.1674 },
  { industry: "家用电器", market_value: 155000, weight: 0.124, asset_weight: 0.1116 },
  { industry: "银行", market_value: 100000, weight: 0.08, asset_weight: 0.072 },
  { industry: "电子", market_value: 77500, weight: 0.062, asset_weight: 0.0558 },
];

export const portfolioBenchmarkFixture = {
  available: true,
  benchmark_name: "沪深300",
  rows: [
    { metric: "年化收益", portfolio: 14.6, benchmark: 8.2, excess: 6.4 },
    { metric: "最大回撤", portfolio: -12.3, benchmark: -15.8, excess: 3.5 },
    { metric: "夏普", portfolio: 1.32, benchmark: 0.86, excess: 0.46 },
    { metric: "波动率", portfolio: 18.4, benchmark: 16.2, excess: -2.2 },
    { metric: "Beta", portfolio: 0.92, benchmark: 1.0, excess: -0.08 },
  ],
};

export const portfolioBacktestFixture = {
  available: true,
  metrics: [
    { key: "ret", label: "区间收益", value: 14.6, unit: "%" },
    { key: "ann", label: "年化", value: 12.1, unit: "%" },
    { key: "mdd", label: "最大回撤", value: -12.3, unit: "%" },
    { key: "sharpe", label: "夏普", value: 1.32 },
    { key: "winrate", label: "胜率", value: 56.4, unit: "%" },
  ],
  equity: [
    { date: "2026-01-02", value: 1.0 },
    { date: "2026-02-02", value: 1.043 },
    { date: "2026-03-02", value: 1.021 },
    { date: "2026-04-02", value: 1.088 },
    { date: "2026-05-02", value: 1.112 },
    { date: "2026-06-02", value: 1.146 },
  ],
  // 批4:summary 绩效 + benchmark 子对象(本次样本空 → 对标 tab 降级「基准数据暂无」)。
  summary: { total_return: 14.6, annual_return: 12.1, max_drawdown: -12.3, volatility: 18.4, sharpe: 1.32, final_equity: 1.146 },
  // FE-QA-BENCHNAME 镜像真后端:有 ts_code 无 name(旧 name 假绿会掩盖 ts_code→人读名分支)。
  benchmark: { ts_code: "000300.SH", equity: [], note: "benchmark data unavailable" },
};

/** FE-HANDOFF-032:risk-snapshot 大对象 {summary, risk_exposure, position_suggestions, snapshot}。 */
// FE-F2-PORTFOLIO-TRUTH ①:真形镜像(snapshot_service._summary + risk_service factor_exposure 读码定形)。
// ★无独立数值风险分:risk_level 三档 str·confidence_score=数据置信 0-100;原 score/grade/items/
// coverage_note 与 factor {name,exposure,benchmark,active} 全臆造已删。
export const riskSnapshotFixture = {
  generated_at: "2026-07-16T09:30:00+08:00",
  realtime: true,
  account_id: 1,
  portfolio_id: null,
  latest_trade_date: "2026-07-15",
  summary: {
    position_count: 6,
    risk_level: "MEDIUM",
    confidence_score: 63.0,
    factor_budget_status: "BREACH",
    factor_budget_breach_count: 1,
    worst_stress_scenario: "行业挤兑",
    worst_stress_loss_pct: -0.082,
    risk_drivers: [
      { type: "concentration", label: "集中度", level: "HIGH", message: "top1 权重 31% 超单票上限 20%" },
      { type: "factor_budget", label: "动量", level: "MEDIUM", message: "动量因子预算破限;覆盖不足" },
      { type: "stress_test", label: "行业挤兑", level: "MEDIUM", message: "最差压力损失 8.2%" },
    ],
    target_equity_exposure: 0.85,
    suggested_cash_ratio: 0.15,
  },
  risk_exposure: {
    factor_exposure: [
      { factor: "valuation", label: "估值", weighted_score: 62.4, coverage_weight: 0.92 },
      { factor: "quality", label: "质量", weighted_score: 71.8, coverage_weight: 0.88 },
      { factor: "growth", label: "成长", weighted_score: 55.1, coverage_weight: 0.88 },
      { factor: "momentum", label: "动量", weighted_score: 38.6, coverage_weight: 0.92 },
      { factor: "liquidity", label: "流动性", weighted_score: null, coverage_weight: 0.0 },
    ],
    style_exposure: [
      { style: "价值", score: 62.4, description: "估值安全边际与分红/复权连续性", tilt: "偏强" },
      { style: "动量", score: 38.6, description: "前复权价格趋势与回撤", tilt: "偏弱" },
    ],
  },
  position_suggestions: { reduce: ["600519.SH"], add: ["300750.SZ"], note: "集中度偏高,建议分散" },
  snapshot: {},
};

/** /risk-exposure 真大对象(无 attribution 契约 → 归因页占位,027②)。 */
export const riskExposureFixture = {
  industry_exposure: industryExposureFixture,
  concentration: { top5_weight: 0.62 },
  factor_exposure: [{ name: "Size", active: 0.62 }],
  style_exposure: [],
  stress_tests: [],
  risk_flags: ["高集中度"],
};

export const attributionFixture = {
  available: true,
  window: "2025-07-21 ~ 2026-07-21",
  total_excess: 2.14,
  specific_return: 0.86,
  residual: 0.04,
  note: "特异收益来自冻结 specific_returns；残差 0.04% 按引擎结果透传，未假装归零。",
  factors: [
    { name: "Size", contribution: 0.82, t_stat: null },
    { name: "Momentum", contribution: 0.61, t_stat: null },
    { name: "行业", contribution: 0.34, t_stat: null },
    { name: "Value", contribution: -0.28, t_stat: null },
    { name: "Volatility", contribution: -0.21, t_stat: null },
  ],
};

// FE-CONSUME-056(K-10 additive):健康态 degraded:false/reasons 空;降级态见 rebalanceDegradedFixture。
export const rebalanceFixture = {
  available: true,
  degraded: false,
  degrade_reasons: [] as string[],
  rows: [
    { ts_code: "600519.SH", stock_name: "贵州茅台", current_weight: 26.8, target_weight: 20.0, diff: -6.8, action: "减持" },
    { ts_code: "300750.SZ", stock_name: "宁德时代", current_weight: 8.9, target_weight: 12.0, diff: 3.1, action: "加仓" },
    { ts_code: "000333.SZ", stock_name: "美的集团", current_weight: 4.0, target_weight: 8.0, diff: 4.0, action: "加仓" },
    { ts_code: "601012.SH", stock_name: "隆基绿能", current_weight: 1.7, target_weight: 0.0, diff: -1.7, action: "清仓" },
  ],
  tca: [
    { label: "佣金", value: 320, unit: "元" },
    { label: "价差成本", value: 1180, unit: "元" },
    { label: "冲击成本", value: 2640, unit: "元" },
    { label: "合计", value: 4140, unit: "元" },
  ],
  // 批4 复审:镜像 Codex 核的真后端 capacity=null(容量口径未标定)→ MSW 也走占位,真假一致、不造假值。
  capacity: null,
  active_exposure: [
    { industry: "食品饮料", weight: 20.0, benchmark_weight: 8.2, active: 11.8 },
    { industry: "电力设备", weight: 24.0, benchmark_weight: 6.4, active: 17.6 },
  ],
  note: "仅建议·不执行真实下单。TCA 为估算(非执行、低置信研究先验);组合容量(缺口③)未接入。",
  as_of: "2026-06-25",
  risk_model_date: "2026-06-24",
};

const unavailableRebalanceBase = {
  available: false,
  rows: [],
  tca: [],
  capacity: null,
  active_exposure: [],
  as_of: "2026-06-25",
  risk_model_date: null,
};

export const rebalanceMissingRiskModelFixture = {
  ...unavailableRebalanceBase,
  note: "调仓建议不可用:优化器数据不足(missing_factor_covariance、missing_specific_risk);检查风险模型/流动性数据是否齐备",
};

/** FE-CONSUME-056(K-10):AUM 缺失降级态——优化行仍可用,TCA/容量不造值(空/null),固定原因「AUM 不可得」。 */
export const rebalanceDegradedFixture = {
  ...rebalanceFixture,
  degraded: true,
  degrade_reasons: ["AUM 不可得"],
  tca: [] as { label: string; value: number; unit: string }[],
  capacity: null,
};

export const rebalanceMissingLiquidityFixture = {
  ...unavailableRebalanceBase,
  note: "调仓建议不可用:优化器数据不足(missing_tca_liquidity);检查风险模型/流动性数据是否齐备",
};

export const rebalanceTurnoverBoundFixture = {
  ...unavailableRebalanceBase,
  note: "调仓建议不可用:单期约束内无可行解;当前持仓与基准的单边换手距离≈42.0%、换手上限 turnover_max=20.0%;当前持仓离基准较远、单期换手上限内到不了位:可调高 turnover_max(query 参)看一步到位,或维持上限分批渐进调仓",
};
