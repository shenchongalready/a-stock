/** 个股页 MSW fixture(开发/截图用,绝不当真数据)。字段对齐 FE-HANDOFF-030。 */
function hms(i: number) {
  const total = 9 * 60 + 30 + i * 4; // 09:30 起,每点 +4 分钟
  const h = Math.floor(total / 60);
  const m = total % 60;
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:00`;
}
export const intradayFixture = {
  ts_code: "600519.SH",
  trade_date: "2026-06-25",
  prev_trade_date: "2026-06-24",
  prev_close: 1680,
  // QA-N2:notes 镜像真后端 list[str](旧字符串形掩盖了 schema 炸点——MSW 全绿真库退空的根源)。
  source: { primary: "sina_minline+sina_1m_kline", fallback: "tencent_minute", notes: ["today_points_from_sina_minline"] },
  fetched_at: "2026-06-25T06:00:00Z",
  today_points: Array.from({ length: 30 }, (_, i) => {
    const price = 1680 + Math.sin(i / 4) * 18 + i * 1.4;
    return { time: hms(i), price, avg_price: 1680 + i * 1.1, volume: 1200 + (i % 6) * 320, amount: price * 1200 };
  }),
  previous_points: [],
};

// GET /stocks/{code}/daily-quotes 真序为 trade_date DESC;260 根覆盖图上最大 240 窗口 + 缓冲。
export const dailyFixture = Array.from({ length: 260 }, (_, i) => {
  const open = 1600 + Math.sin(i / 5) * 40 + i * 3;
  const close = open + (i % 3 === 0 ? 12 : -9);
  const d = new Date(Date.UTC(2025, 6, 1 + i));
  return { trade_date: d.toISOString().slice(0, 10), open, high: Math.max(open, close) + 8, low: Math.min(open, close) - 8, close, vol: 1e6 + i * 1e4 };
}).reverse();

export const riskScoreFixture = {
  score: 28,
  grade: "B",
  breakdown: [
    { factor: "现金流", delta: -6 },
    { factor: "估值", delta: 4 },
  ],
  input: { trends_summary: "稳健", valuation_percentiles: {} },
};
export const valuationVerdictFixture = {
  verdict: "合理偏贵",
  pe_ttm: 28.4,
  peg: 1.2,
  pe_anchor: 25.1,
  anchor_deviation_pct: 13.1,
  years_to_anchor: 1.5,
  samples: 60,
  reason: ["PE 高于锚 13%", "成长可消化估值"],
};
// 复审:factors 项真字段 = score/direction/confidence(无 grade,Codex 真库核)。
export const factorSnapshotFixture = {
  ts_code: "600519.SH",
  freshness: "fresh",
  composite_score: 68,
  composite_direction: "偏多",
  generated_at: "2026-06-25T01:00:00Z",
  factors: [
    { key: "value", label: "价值", score: 35, direction: "看空", confidence: 0.42 },
    { key: "growth", label: "成长", score: 72, direction: "看多", confidence: 0.78 },
    { key: "quality", label: "质量", score: 88, direction: "看多", confidence: 0.85 },
    { key: "momentum", label: "动量", score: 54, direction: "中性", confidence: 0.5 },
    { key: "volatility", label: "低波", score: 61, direction: "看多", confidence: 0.66 },
  ],
};
// 复审:近5日序列用 points[].main_net;真机不稳(常 0~1 点)→ fixture 给 3 点演示「有几点渲几点 + 不全标注」。
export const fundFlowFixture = {
  main_net_sum: 3.4e8,
  summary: { main_net_amt: 3.4e8, main_net_pct: 4.2, super_big_net: 1.8e8 },
  latest: { main_net_amt: 2.1e7 },
  points: [
    { trade_date: "2026-06-23", main_net: 1.2e8 },
    { trade_date: "2026-06-24", main_net: -0.6e8 },
    { trade_date: "2026-06-25", main_net: 2.1e8 },
  ],
  provider: "tushare",
  source_quality: "ok",
};
export const dragonTigerFixture = [
  { ts_code: "600519.SH", name: "贵州茅台", reason: "日涨幅偏离 +7%", net_buy_amt: 2.1e8, trade_date: "2026-06-24" },
  { ts_code: "300750.SZ", name: "宁德时代", reason: "连续三日跌幅", net_buy_amt: -1.3e8, trade_date: "2026-06-24" },
];
export const eventsByStockFixture = [
  { event_title: "拟提高分红比例至 75%", event_summary: "公司公告拟提升现金分红比例,股东回报增强。", impact_direction: "利好", impact_level: "中", market_validation: { status: "confirmed", summary: "T+3 跑赢行业 +2.1%", window: "T+3", return_pct: 2.1 }, event_date: "2026-06-24" },
  { event_title: "原材料成本上行", event_summary: "包装/物流成本季度环比上行,毛利率承压。", impact_direction: "利空", impact_level: "低", market_validation: { status: "neutral", summary: "T+5 持平", window: "T+5", return_pct: 0 }, event_date: "2026-06-20" },
];
export const llmChatFixture = {
  content: "贵州茅台当前估值处于合理偏贵区间(PE 高于锚约 13%),基本面稳健、现金流充沛;主力资金近日净流入,短期偏多。关注分红政策落地与成本端变化。",
  model: "claude-opus",
  provider: "anthropic",
  audit_id: "audit-llm-7c1",
  latency_ms: 1840,
};

// 复审新端点 fixture(对齐 Codex 真库核字段;valuation-percentile/financial-trends 子字段名 dev 暂拟、待 openapi/Codex 核)。
export const stockInfoFixture = {
  ts_code: "600519.SH",
  name: "贵州茅台",
  industry: "白酒",
  sw_industry_l1: "食品饮料",
  sw_industry_l2: "白酒Ⅱ",
  sw_industry_l3: "白酒Ⅲ",
};
// 微调单:valuation-percentile 真 shape = percentiles 嵌套对象 {pe_ttm,pb,ps_ttm,dv_ttm}.{current,percentile,min,max,median,samples}。
export const valuationPercentileFixture = {
  ts_code: "600519.SH",
  window_days: 750,
  samples: 720,
  latest_trade_date: "2026-06-25",
  percentiles: {
    pe_ttm: { current: 28.4, percentile: 78, min: 18, max: 42, median: 30, samples: 720 },
    pb: { current: 9.6, percentile: 64, min: 6, max: 13, median: 9, samples: 720 },
    ps_ttm: { current: 12.1, percentile: 70, min: 8, max: 16, median: 11, samples: 720 },
    dv_ttm: { current: 1.8, percentile: 32, min: 0.8, max: 3.2, median: 2.1, samples: 720 },
  },
};
export const valuationPercentileEmptyFixture = {
  ts_code: "600519.SH",
  samples: 0,
  percentiles: {},
};
// 微调单:financial-trends 真 shape = trends(按 key:{latest,average,direction,improving,first,last})+ series[];无 yoy 字段。
// 补接单 B5:公告洞察(Codex 核字段 announcement_type/title/key_points/metrics/risk_level)。
export const announcementInsightsFixture = [
  {
    announcement_type: "分红方案",
    title: "2025 年度利润分配预案",
    ann_date: "2026-06-24",
    key_points: ["每 10 股派 308 元", "分红比例 75%", "股东回报持续提升"],
    metrics: {
      dividend_ratio: 75,
      yield_pct: 1.8,
      parse_status: "parsed",
      page_count: 8,
      parsed_pages: 8,
      pdf_path: "/srv/a-stock/announcements/600519.pdf",
      pdf_url: "https://example.invalid/600519.pdf",
      parser: "pypdf",
      parse_error: null,
      warnings: [],
      score_reasons: ["dividend evidence"],
      evidence_snippets: ["每 10 股派 308 元"],
    },
    risk_level: "低",
  },
  { announcement_type: "经营数据", title: "一季度经营情况说明", ann_date: "2026-04-28", key_points: ["营收同比 +9.6%", "直营占比提升"], metrics: { revenue_yoy: 9.6 }, risk_level: "中" },
];
// 补接单 B6:机构研报评级(Codex 核字段 summary + items)。
// FUNC-004 P1-3:target_price_consensus 真形对象(eastmoney_research_service:623 七键·数字自洽:
// low=min(lows) high=max(highs) avg_*=均值·sources 镜像 target_records 形截 8)。原臆造 number 1980
// 恰是掩盖「真响应对象 parse 炸 → 整包退空 → 评级面恒空」的 fixture 谎言。
export const researchSignalsFixture = {
  summary: {
    latest_rating: "买入",
    consensus: "增持",
    target_price_consensus: {
      count: 3,
      low: 1900,
      high: 2100,
      avg_low: 1950,
      avg_high: 2050,
      avg_mid: 2000,
      sources: [
        { org_name: "中金公司", publish_date: "2026-06-20", target_price_low: 2000, target_price_high: 2100, target_price_mid: 2050, context: null },
        { org_name: "华泰证券", publish_date: "2026-06-18", target_price_low: 1900, target_price_high: 2000, target_price_mid: 1950, context: null },
        { org_name: "国泰君安", publish_date: "2026-06-12", target_price_low: 1950, target_price_high: 2050, target_price_mid: 2000, context: null },
      ],
    },
    forecast_consensus: { eps_2026: 72.1 },
    rating_distribution: { 买入: 18, 增持: 6, 中性: 2, 减持: 0 },
  },
  items: [
    { org_name: "中金公司", publish_date: "2026-06-20", rating: "买入", rating_change: "维持", target_price: 2050 },
    { org_name: "华泰证券", publish_date: "2026-06-18", rating: "增持", rating_change: "上调", target_price: 1950 },
    { org_name: "国泰君安", publish_date: "2026-06-12", rating: "买入", rating_change: "维持", target_price: 1980 },
  ],
};
// 补接单 B7:行业对标(Codex 核真 shape = comparison 嵌套 Record + peers 无 ROE)。
export const industryComparisonFixture = {
  ts_code: "600519.SH",
  name: "贵州茅台",
  industry: "白酒",
  comparison: {
    // P2-A:rank_pct 真量纲 ratio 0-1(PeerTab ×100 显示);0.62→行业排名 62%。
    pe_ttm: { target: 28.4, industry_avg: 24.1, industry_median: 22.8, rank_pct: 0.62, samples: 20 },
    pb: { target: 9.6, industry_avg: 6.2, industry_median: 5.4, rank_pct: 0.88, samples: 20 },
    ps_ttm: { target: 12.1, industry_avg: 8.3, industry_median: 7.6, rank_pct: 0.8, samples: 20 },
    dv_ttm: { target: 1.8, industry_avg: 2.4, industry_median: 2.2, rank_pct: 0.3, samples: 20 },
  },
  peers: [
    { ts_code: "000858.SZ", name: "五粮液", pe_ttm: 19.6, pb: 4.8, total_mv: 6.4e11, ps_ttm: 8.1, dv_ttm: 2.6 },
    { ts_code: "000568.SZ", name: "泸州老窖", pe_ttm: 17.2, pb: 5.1, total_mv: 2.1e11, ps_ttm: 7.4, dv_ttm: 2.9 },
    { ts_code: "002304.SZ", name: "洋河股份", pe_ttm: 14.1, pb: 2.9, total_mv: 1.3e11, ps_ttm: 5.2, dv_ttm: 3.4 },
  ],
};
export const financialTrendsFixture = {
  ts_code: "600519.SH",
  periods: 6,
  trends: {
    roe: { latest: 32.1, average: 30.5, direction: "up", improving: true, first: 28.0, last: 32.1 },
    netprofit_margin: { latest: 52.3, average: 50.1, direction: "up", improving: true, first: 48.0, last: 52.3 },
    grossprofit_margin: { latest: 91.5, average: 91.2, direction: "down", improving: false, first: 91.8, last: 91.5 },
    eps: { latest: 18.2, average: 16.0, direction: "up", improving: true, first: 14.0, last: 18.2 },
  },
  // P2 精确同比:含去年同期(20250331 对 20260331 季对齐)→ FundamentalTab 显真同比%;否则退趋势方向。
  series: [
    { end_date: "20250331", roe: 28.5, grossprofit_margin: 92.0, netprofit_margin: 49.0, eps: 15.0, bps: 170, ocfps: 18 },
    { end_date: "20251231", roe: 31.0, grossprofit_margin: 91.6, netprofit_margin: 51.0, eps: 16.5, bps: 180, ocfps: 20 },
    { end_date: "20260331", roe: 32.1, grossprofit_margin: 91.5, netprofit_margin: 52.3, eps: 18.2, bps: 188, ocfps: 22 },
  ],
};
export const financialTrendsEmptyFixture = {
  ts_code: "600519.SH",
  periods: 0,
  trends: {},
  series: [],
};

// FE-5(K-4):chain-mappings(CONTRACT-FINAL 真态:投影 stats+horizon;evidence 五 kind[040 补 corporate_action_successor·真库 ACTIVE 实测值];一条 stats=null 退化演示)。
export const chainMappingsFixture = {
  items: [
    {
      mapping_id: 101,
      topic: "AI 算力",
      node: "推理芯片",
      relation_type: "核心供应商",
      relation_strength: 0.85,
      status: "ACTIVE",
      validation_stats: { sample_n: 14, hit_ratio: 0.71, t_stat: 2.34, horizon: "T+1" },
      evidence_refs: [
        { kind: "investor_qa", ref_id: 9001, url: "https://irm.example/q/9001", snippet: "公司确认为其推理芯片供应链一级供应商。", confidence_tier: 0.8, observed_at: "2026-06-30" },
        { kind: "announcement_mention", ref_id: 9002, snippet: "年报供应商章节提及。", confidence_tier: 0.65, observed_at: "2026-04-28" },
        { kind: "corporate_action_successor", ref_id: 9004, snippet: "并购重组后继承原主机厂映射标的。", confidence_tier: 0.8, observed_at: "2026-07-08" },
      ],
    },
    {
      mapping_id: 102,
      topic: "液冷服务器",
      node: null,
      relation_type: "参股布局",
      relation_strength: 0.62,
      status: "ACTIVE",
      validation_stats: null, // 事件研究窗口未回填 → 前端「验证统计待计算」
      evidence_refs: [{ kind: "news_cooccur", ref_id: 9003, snippet: "近 30 日新闻共现 6 次。", confidence_tier: 0.6, observed_at: "2026-07-02" }],
    },
    {
      mapping_id: 103,
      topic: "先进封装",
      node: "设备验证",
      relation_type: "间接供应",
      relation_strength: 0.61,
      status: "ACTIVE",
      // 真服务 n<5 时 t=null；前端只据 sample_n 标低置信，不虚构 t/verdict。
      validation_stats: { sample_n: 3, hit_ratio: 0.67, t_stat: null, horizon: "T+3" },
      evidence_refs: [{ kind: "ir_record", ref_id: 9005, snippet: "调研纪要披露设备处于客户验证阶段。", confidence_tier: 0.8, observed_at: "2026-07-12" }],
    },
  ],
};
