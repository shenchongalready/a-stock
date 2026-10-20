/** 今日页 MSW fixture(开发/截图用,绝不当真数据)。字段对齐 FE-HANDOFF-029 真后端。 */
// role 用真后端真值 "ADMIN"(大写,2026-07-01 真数据核)→ 镜像真后端、防大小写假绿。
export const authMeFixture = { id: 1, username: "research", role: "ADMIN", display_name: "研究员", email: "research@lingji.cn", status: "active" };

export const accountOverviewFixture = {
  scope: "all",
  total_assets: 1284500,
  market_value: 1156100,
  cash_balance: 128400,
  floating_pnl: 4820,
  floating_pnl_ratio: 0.0042,
  position_count: 8,
  // 批4:overview 真有集中度(个股聚合口径·BE-013 下沉)。
  top1_weight: 0.268,
  top3_weight: 0.397,
  hhi: 0.142,
  // FE-CONSUME-001 d(BE-013 ③):当日盈亏(金额·元)+ 覆盖(批1-fix:真值=对象 {covered,total}·镜像真后端·别再用 num 假绿)。
  today_pnl: 1860,
  today_pnl_coverage: { covered: 7, total: 8 },
};

// 批3 B:今日优先级用 priority/source_type/stock_name/payload.rule_type(action-queue 真字段)。P2:多样化(不同 action/stock,验 stock_name 渲染、别单一/重复)。
export const actionQueueFixture = [
  { id: 1, kind: "止盈", action_type: "止盈", stock_name: "宁德时代", ts_code: "300750.SZ", title: "宁德时代 触及目标价 268.0", message: "持仓 600 股 · 浮盈 +14.2%", value: 4820, status: "pending", priority: 92, source_type: "trade_plan", payload: { rule_type: "target_price" } },
  { id: 2, kind: "加仓", action_type: "加仓", stock_name: "贵州茅台", ts_code: "600519.SH", title: "贵州茅台 回踩 20 日均线", message: "计划仓位 8% · 当前 5.4%", status: "pending", priority: 78, source_type: "signal", payload: { rule_type: "ma_pullback" } },
  { id: 3, kind: "预警", action_type: "止损", stock_name: "隆基绿能", ts_code: "601012.SH", title: "隆基绿能 跌破止损线 18.5", message: "持仓 1200 股 · 浮亏 -6.1%", value: -1340, status: "pending", priority: 85, source_type: "alert", payload: { rule_type: "stop_loss" } },
  { id: 4, kind: "建仓", action_type: "买入", stock_name: "美的集团", ts_code: "000333.SZ", title: "美的集团 突破平台", message: "研判采纳 · 建议仓位 5%", status: "pending", priority: 70, source_type: "trade_plan", payload: { rule_type: "breakout" } },
  { id: 5, kind: "减仓", action_type: "卖出", stock_name: "赛力斯", ts_code: "601127.SH", title: "赛力斯 冲高回落", message: "浮盈 +32% · 部分止盈", value: 7260, status: "pending", priority: 64, source_type: "signal", payload: { rule_type: "take_profit" } },
];

// S2 · K-3:GET /action-queue?group_by=lifecycle(5 键;VERIFY 伪 item id=null/actionable=false/GO_VERIFY,镜像 queue.py)。
export const actionQueueGroupedFixture = {
  groups: [
    {
      key: "VERIFY",
      count: 5,
      top: [
        { id: null, ts_code: "600519.SH", stock_name: "贵州茅台", source_type: null, source_id: null, action: "GO_VERIFY", priority: null, status: null, payload: { ts_code: "600519.SH" }, due_at: null, created_at: "2026-07-04T02:00:00Z", actionable: false },
        { id: null, ts_code: "000858.SZ", stock_name: "五粮液", source_type: null, source_id: null, action: "GO_VERIFY", priority: null, status: null, payload: { ts_code: "000858.SZ" }, due_at: null, created_at: "2026-07-04T01:00:00Z", actionable: false },
      ],
    },
    { key: "REPORT", count: 1, top: [{ id: 21, ts_code: "000333.SZ", stock_name: "美的集团", source_type: "REPORT_DONE", source_id: 9, action: "REVIEW_REPORT", priority: 20, status: "PENDING", payload: null, due_at: null, created_at: "2026-07-05T01:00:00Z", actionable: true }] },
    { key: "EVENT", count: 1, top: [{ id: 22, ts_code: "601127.SH", stock_name: "赛力斯", source_type: "EVENT_HIT", source_id: 7, action: "待重估", priority: 15, status: "PENDING", payload: { event_id: 7 }, due_at: null, created_at: "2026-07-05T02:00:00Z", actionable: true }] },
    { key: "REVIEW", count: 0, top: [] },
    {
      key: "ALERT",
      count: 2,
      top: [
        { id: 23, ts_code: "601012.SH", stock_name: "隆基绿能", source_type: "ALERT", source_id: 3, action: "止损", priority: 10, status: "PENDING", payload: { rule_type: "stop_loss" }, due_at: null, created_at: "2026-07-05T03:00:00Z", actionable: true },
        { id: 24, ts_code: "300750.SZ", stock_name: "宁德时代", source_type: "ALERT", source_id: 4, action: "止盈", priority: 30, status: "ACKED", payload: { rule_type: "target_price" }, due_at: null, created_at: "2026-07-05T02:30:00Z", actionable: true },
      ],
    },
  ],
};

// 批3 C:市场宽度(/analytics/market/breadth)。
export const marketBreadthFixture = {
  advancing: 2841,
  declining: 1996,
  unchanged: 213,
  limit_up: 62,
  limit_down: 9,
  total: 5050,
  trade_date: "2026-06-25",
};

// 批3 A:自选盘信号(/technical/{code}/signals);signals[0].direction 定色、type 作 chip。
export const technicalSignalsFixture = {
  signals: [
    { name: "均线多头", type: "均线多头", direction: "看多", bias: "多" },
    { name: "MACD 金叉", type: "MACD 金叉", direction: "看多", bias: "多" },
  ],
  snapshot: { ma5: 1710, ma20: 1660, rsi14: 58 },
  latest_close: 1724.5,
  latest_date: "2026-06-25",
};

// FE-F3 P1-07:status 镜像后端真值域 TRADE_PLAN_STATUSES{DRAFT,ACTIVE,QUEUED,FILLED,EXPIRED,ABANDONED}
// (原 "pending" 臆造值不在值域,恰是掩盖「待执行恒空」的 fixture 谎言);三条铺 ACTIVE/DRAFT/FILLED
// 三态,供 handler 按 ?status= 精确过滤(镜像服务端 `status = :status` 单值行为)演真。
export const tradePlansFixture = {
  rows: [
    {
      id: 11, ts_code: "600519.SH", stock_name: "贵州茅台", direction: "买入", status: "ACTIVE",
      plan_price: 1680, take_profit_price: 1850, stop_loss_price: 1600, position_pct: 0.08, position_shares: 100,
      filled_shares: 0, fill_count: 0, realized_pnl_ratio: null, simulated_pnl: null, simulated_return_ratio: null, confidence: 0.72,
      rationale: "估值处合理偏贵下沿、PEG 1.2;主力资金近 3 日净流入,分红预期催化。回踩 20 日线分批建仓。",
      citations: [
        { title: "贵州茅台·九段研判", source: "AI 研判", kind: "report" },
        { title: "拟提高分红比例至 75%", source: "上交所", kind: "news" },
      ],
      source_report_id: 901,
    },
    {
      id: 12, ts_code: "601012.SH", stock_name: "隆基绿能", direction: "卖出", status: "DRAFT",
      plan_price: 18.5, take_profit_price: 16, stop_loss_price: 19.2, position_pct: 0,
      filled_shares: 0, fill_count: 0, simulated_pnl: null, simulated_return_ratio: null, confidence: 0.64,
      // P2-A:position_pct 真量纲 ratio(0.06=6%)。
      rationale: "跌破 60 日均线 + 排产指引下调,供给过剩压制;止损离场。",
      citations: [{ title: "光伏排产下调", source: "上海证券报", kind: "news" }],
    },
    {
      id: 13, ts_code: "300750.SZ", stock_name: "宁德时代", direction: "加仓", status: "FILLED",
      plan_price: 191, take_profit_price: 230, stop_loss_price: 175, position_pct: 0.06,
      filled_shares: 100, fill_count: 2, simulated_pnl: null, simulated_return_ratio: null, confidence: 0.58,
      // R1-08:无引用卡镜像真库实态(citations 可为空)→ rationale 弱标注分支有演示、防回归。
      rationale: "短期超跌、麒麟电池新订单;but 估值仍高,小仓位试探。",
      citations: [],
    },
  ],
  total: 3,
  limit: 50,
  offset: 0,
};

// FE-CONSUME-001 b:批量日线(/market/daily-quotes/batch)——多股多日,按 ts_code 分组供 spark。镜像 DailyQuoteRow{ts_code/trade_date/close/pct_chg…}。
function batchSeries(code: string, base: number) {
  const rows: { ts_code: string; trade_date: string; close: number; pct_chg: number }[] = [];
  let c = base;
  for (let i = 0; i < 12; i++) {
    const day = `202606${String(14 + i).padStart(2, "0")}`;
    const chg = (((i * 37) % 11) - 5) / 100; // 确定性伪波动
    c = Math.round(c * (1 + chg) * 100) / 100;
    rows.push({ ts_code: code, trade_date: day, close: c, pct_chg: chg * 100 });
  }
  return rows;
}
export const dailyQuotesBatchFixture = [
  ...batchSeries("600519.SH", 1650),
  ...batchSeries("300750.SZ", 200),
  ...batchSeries("601012.SH", 19),
  ...batchSeries("000333.SZ", 63),
];

// FE-CONSUME-001 c:组合估值分位(percentiles 0-100 + coverage ratio + coverage_by_metric)。
// FE-F2-PORTFOLIO-TRUTH ②:真键 portfolio_percentiles + 真单位 0-1(analytics_service:251·原 percentiles/0-100 臆造)。
export const portfolioValuationPercentileFixture = {
  account_id: 1,
  window_days: 1095,
  holdings: 6,
  covered_holdings: 5,
  portfolio_percentiles: { pe_ttm: 0.42, pb: 0.58, ps_ttm: 0.37, dv_ttm: 0.71 },
  coverage: 0.86,
  coverage_by_metric: { pe_ttm: 0.86, pb: 0.86, ps_ttm: 0.74, dv_ttm: 0.62 },
};

export const watchlistFixture = [
  // group_id 真字段:批6 自选分组数量从此前端聚合(茅台/招行→高股息组3,宁德→AI观察组2)。
  // FE-1(B-1 迁移 082 后):行带 stage/source(存量回填 CANDIDATE/MANUAL,Codex 真库 gate 口径)。
  // FE-2:分组/来源多样化(VERIFYING/VERIFIED + SCREENER/EVENT/THEME + note/stage_changed_at)演示候选池三组。
  { id: 1, ts_code: "600519.SH", stock_name: "贵州茅台", group_id: 3, stage: "CANDIDATE", source: "MANUAL", note: "高股息池核心", created_at: "2026-06-20T02:00:00Z" },
  { id: 2, ts_code: "300750.SZ", stock_name: "宁德时代", group_id: 2, stage: "VERIFYING", source: "SCREENER", source_ref_id: "PE<30 且 ROE>15%", note: "NL 圈选一批", created_at: "2026-06-21T02:00:00Z", stage_changed_at: "2026-07-04T06:00:00Z" },
  { id: 3, ts_code: "601012.SH", stock_name: "隆基绿能", group_id: 2, stage: "CANDIDATE", source: "EVENT", source_ref_id: "7", created_at: "2026-06-22T02:00:00Z" },
  { id: 4, ts_code: "000333.SZ", stock_name: "美的集团", group_id: 3, stage: "VERIFIED", source: "THEME", source_ref_id: "2", note: "九段研判已过", created_at: "2026-06-23T02:00:00Z", stage_changed_at: "2026-07-05T08:00:00Z" },
];

// FE-7 P1(K-5):定向新闻流(match_method=targeted_fetch 过滤结果;响应仍 article 行,不带 match_method 字段——镜像 query.py SELECT a.*)。
// FE-HANDOFF-037:+matched_stocks 恒数组(三形态:0.92 确定/0.86 提及/0.7 无档;id 21 为 show-all 多链演示按 code 过滤)。
export const targetedNewsFixture = [
  { id: 21, title: "贵州茅台:经销商大会释放 2026 配额增量信号", summary: "定向抓取·公司渠道调研纪要要点。", source: "定向抓取·酒业家", published_at: "2026-07-08T00:40:00Z", sentiment: "利好", matched_ts_codes: ["600519.SH"], matched_stocks: [{ ts_code: "600519.SH", name: "贵州茅台", relation_type: "subject", match_method: "targeted_fetch", confidence: 0.92 }, { ts_code: "000858.SZ", name: "五粮液", relation_type: "mentioned", match_method: "name_channel", confidence: 0.86 }] },
  { id: 22, title: "宁德时代获欧洲车企新一轮电池定点", summary: "定向抓取·供应链核实。", source: "定向抓取·高工锂电", published_at: "2026-07-07T23:50:00Z", sentiment: "利好", matched_ts_codes: ["300750.SZ"], matched_stocks: [{ ts_code: "300750.SZ", name: "宁德时代", relation_type: "mentioned", match_method: "targeted_fetch", confidence: 0.86 }] },
  { id: 23, title: "锂电材料价格周度企稳", summary: "定向抓取·行业周报。", source: "定向抓取·鑫椤锂电", published_at: "2026-07-07T22:00:00Z", sentiment: "中性", matched_ts_codes: ["300750.SZ"], matched_stocks: [{ ts_code: "300750.SZ", name: "宁德时代", relation_type: "industry", match_method: "targeted_fetch", confidence: 0.7 }] },
];

// 批5:matched_ts_codes[](关联代码 chips);Codex 核 /news 真字段。
export const newsFixture = [
  { id: 1, title: "央行重启 14 天逆回购,呵护跨季流动性", summary: "投放规模超预期,跨季资金面无忧。", source: "新华财经", published_at: "2026-06-25T01:10:00Z", sentiment: "利好", matched_ts_codes: ["600036.SH", "601398.SH"] },
  // FE-BUG-NEWSIND 镜像真后端:related_industries 存在逗号串形(旧纯数组 fixture 掩盖整行掉的炸点)。
  { id: 2, title: "半导体板块走强,北向资金净买入居首", summary: "国产替代叙事再起,设备/材料领涨。", source: "财联社", published_at: "2026-06-25T01:30:00Z", sentiment: "利好", matched_ts_codes: ["688256.SH", "002371.SZ"], related_industries: "PVDF概念,氟化工概念" },
  { id: 3, title: "新能源车 5 月销量同比 +18%", summary: "渗透率续升,但价格战担忧未消。", source: "证券时报", published_at: "2026-06-25T00:50:00Z", sentiment: "中性", matched_ts_codes: ["002594.SZ", "300750.SZ"] },
  { id: 4, title: "部分光伏企业下调三季度排产指引", summary: "供给过剩压力延续,板块情绪偏弱。", source: "上海证券报", published_at: "2026-06-25T00:20:00Z", sentiment: "利空", matched_ts_codes: ["601012.SH"] },
];
// 批5:Polymarket 概率温度计(/macro/event-probabilities)。
export const macroEventProbabilitiesFixture = {
  disclaimer: "概率来自 Polymarket 预测市场,仅作市场情绪参考 · 非投资依据。",
  rows: [
    { question: "美联储 9 月是否降息 25bp", outcome: "是", probability: 0.68, end_date: "2026-09-18", fetched_at: "2026-07-14T13:30:00+08:00" },
    { question: "本季度 A 股是否收阳", outcome: "是", probability: 0.54, end_date: "2026-09-30", fetched_at: "2026-07-14T13:30:00+08:00" },
    { question: "国产大模型年内是否再融资超百亿", outcome: "是", probability: 0.41, end_date: "2026-12-31", fetched_at: "2026-07-14T13:30:00+08:00" },
    { question: "北向资金本月是否净流入", outcome: "是", probability: 0.62, end_date: "2026-06-30", fetched_at: "2026-07-14T13:30:00+08:00" },
  ],
};

export const holdingsNewsFixture = {
  matched_ts_codes: ["600519.SH", "300750.SZ"],
  related_ts_codes: "600519.SH,300750.SZ",
  news: [
    { id: 21, title: "贵州茅台:拟提高分红比例至 75%", source: "上交所", published_at: "2026-06-24T08:00:00Z" },
    { id: 22, title: "宁德时代:麒麟电池新订单落地", source: "公司公告", published_at: "2026-06-24T09:30:00Z" },
  ],
};

/** FE-HANDOFF-048:行业资金流四态必须逐态镜像,避免默认成功态掩盖口径/缓存/不可用分支。 */
export const industryFundFlowFixture = {
  source: "eastmoney_push2",
  source_quality: "live",
  error: null,
  fetched_at: "2026-07-15T10:20:00+08:00",
  items: [
    { code: "801080", name: "半导体", pct_chg: 2.45, main_net_amt: 1.2e9, main_net_pct: 4.2, super_big_net: 5.1e8, leader_name: "中芯国际", leader_pct_chg: null },
    { code: "801120", name: "白酒", pct_chg: 0.82, main_net_amt: 3.4e8, main_net_pct: 1.3, super_big_net: 1.2e8, leader_name: "贵州茅台", leader_pct_chg: null },
    { code: "801730", name: "新能源", pct_chg: -1.32, main_net_amt: -5.6e8, main_net_pct: -2.8, super_big_net: -2.1e8, leader_name: "宁德时代", leader_pct_chg: null },
    { code: "801150", name: "医药", pct_chg: 0.31, main_net_amt: 1.1e8, main_net_pct: 0.6, super_big_net: 4.2e7, leader_name: "恒瑞医药", leader_pct_chg: null },
    { code: "801780", name: "银行", pct_chg: -0.45, main_net_amt: -2.2e8, main_net_pct: -0.9, super_big_net: -8.4e7, leader_name: "招商银行", leader_pct_chg: null },
    { code: "801160", name: "光伏", pct_chg: -2.1, main_net_amt: -8.1e8, main_net_pct: -3.6, super_big_net: -3.2e8, leader_name: "隆基绿能", leader_pct_chg: null },
  ],
};

export const industryFundFlowDegradedFixture = {
  source: "ths_hyzjl",
  source_quality: "degraded_semantics",
  error: "eastmoney: connection reset",
  fetched_at: "2026-07-15T10:21:00+08:00",
  items: [
    { code: "881121", name: "半导体", pct_chg: 2.31, main_net_amt: 9.8e8, main_net_pct: null, super_big_net: null, leader_name: "中芯国际", leader_pct_chg: 4.15 },
    { code: "881105", name: "白酒", pct_chg: 0.76, main_net_amt: 2.9e8, main_net_pct: null, super_big_net: null, leader_name: "贵州茅台", leader_pct_chg: 1.08 },
  ],
};

export const industryFundFlowStaleFixture = {
  ...industryFundFlowFixture,
  source_quality: "stale_cache",
  error: "eastmoney: timeout; ths_hyzjl: unavailable; stockstar: unavailable",
  fetched_at: "2026-07-15T09:30:00+08:00",
};

export const industryFundFlowUnavailableFixture = {
  source: "none",
  source_quality: "unavailable",
  error: "all providers unavailable and last-good cache missing",
  fetched_at: "2026-07-15T10:22:00+08:00",
  items: [],
};

type IndexQuote = { name: string; price: number; chg: number; pct_chg: number; open?: number; high?: number; low?: number; pre_close?: number; pe_ttm?: number; pb?: number; total_mv?: number; circ_mv?: number; turnover?: number; amplitude?: number; amount?: number; volume?: number };
const INDEX_QUOTES: Record<string, IndexQuote> = {
  "000001.SH": { name: "上证指数", price: 3287.41, chg: 18.62, pct_chg: 0.57 },
  "399001.SZ": { name: "深证成指", price: 10142.8, chg: -32.1, pct_chg: -0.32 },
  "399006.SZ": { name: "创业板指", price: 2061.55, chg: 9.84, pct_chg: 0.48 },
  "000688.SH": { name: "科创 50", price: 1043.21, chg: 12.43, pct_chg: 1.2 },
  "899050.BJ": { name: "北证 50", price: 1186.74, chg: -8.31, pct_chg: -0.69 },
  "000905.SH": { name: "中证 500", price: 5642.18, chg: 21.7, pct_chg: 0.39 },
  // 自选盘 成交/换手列(/quote/realtime amount/turnover 真字段)。
  "300750.SZ": { name: "宁德时代", price: 191.2, chg: -6.8, pct_chg: -3.43, amount: 8.6e9, volume: 4.5e7, turnover: 1.04 },
  "601012.SH": { name: "隆基绿能", price: 18.42, chg: -1.18, pct_chg: -6.02, amount: 2.1e9, volume: 1.1e8, turnover: 1.52 },
  "000333.SZ": { name: "美的集团", price: 64.5, chg: 0.7, pct_chg: 1.1, amount: 1.8e9, volume: 2.8e7, turnover: 0.41 },
  // 个股头部 reading bars:open/high/low/pre_close + 复审 pe_ttm/pb/total_mv/circ_mv/turnover/amplitude(均 Codex 核 /quote/realtime 真有字段)。
  "600519.SH": { name: "贵州茅台", price: 1724.5, chg: 44.5, pct_chg: 2.65, open: 1690, high: 1735, low: 1683, pre_close: 1680, pe_ttm: 28.4, pb: 9.6, total_mv: 2.16e12, circ_mv: 2.16e12, turnover: 0.62, amplitude: 3.1, amount: 6.2e9, volume: 3.6e6 },
};

/** 按请求 codes 返实时行情(chg/pct_chg/quote_time/status)。 */
export function realtimeForCodes(codes: string[]) {
  return codes.map((c) => {
    const q = INDEX_QUOTES[c];
    return q
      ? { ts_code: c, ...q, quote_time: "2026-06-25T06:00:00Z", status: "OK" }
      : { ts_code: c, name: c, price: null, chg: null, pct_chg: null, quote_time: null, status: "NOT_FOUND" };
  });
}
