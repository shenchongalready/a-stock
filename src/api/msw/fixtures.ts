/**
 * 契约 fixture:按 FE-HANDOFF-026 shape 造样例(开发/测试用,**绝不当真数据进生产**)。
 * 给 MSW handlers + 契约测试(防 zod 漂移)共用。
 */

export const reportRowFixture = {
  id: 1,
  legacy_report_id: null,
  family_id: null,
  user_id: 1,
  account_id: null,
  portfolio_id: null,
  report_type: "stock_analysis",
  title: "贵州茅台 · 九段研判",
  file_path: null,
  status: "done",
  generated_at: "2026-06-25T01:30:00Z",
  created_at: "2026-06-25T01:30:00Z",
  subject_ts_code: "600519.SH",
};

export const reportDetailFixture = {
  ...reportRowFixture,
  content_markdown: "## 核心结论\n买入观察。",
  updated_at: "2026-06-25T01:31:00Z",
  confidence: 0.78,
  model: "claude-opus",
  audit_id: "audit-9f2",
  sections: [
    { key: "thesis", title: "核心结论", content: "买入观察。", status: "ok", missing_reason: null, citations: [] },
  ],
  citations: [
    { news_id: 24062501, title: "贵州茅台 2024 年年度报告", source: "上交所", date: "2025-03-29" },
  ],
  missing_sections: [],
};

/** CONTRACT-FINAL K-12:合法 200 tombstone，正文域与 provenance 必须清空。 */
export const reportRetractedFixture = {
  ...reportRowFixture,
  status: "RETRACTED",
  content_markdown: null,
  file_path: null,
  updated_at: "2026-07-18T10:05:00+08:00",
  retracted_at: "2026-07-18T10:00:00+08:00",
  retracted_reason: "来源数据治理复核未通过",
  sections: [],
  citations: [],
  missing_sections: [],
  confidence: null,
  model: null,
};

/** 盘前简报专用 fixture(P2 真数据核:停复用个股研判 reportDetailFixture)。市场综述 + mood + 段落 + 引用。 */
export const premarketBriefFixture = {
  ...reportRowFixture,
  id: 9001,
  report_type: "premarket_brief",
  title: "盘前简报 · 2026-06-26",
  subject_ts_code: null,
  confidence: 0.7,
  model: "claude-opus",
  updated_at: "2026-06-26T00:35:00Z",
  content_markdown:
    "## 市场综述\n隔夜美股收涨、纳指 +1.2%;A50 期指小幅高开。市场情绪 **偏多**(北向连续 3 日净流入),但成交未明显放量、追高需谨慎。\n\n## 板块聚焦\n- **半导体**:国产替代催化,设备/材料领涨,关注订单兑现。\n- **白酒**:估值修复延续,分红预期支撑。\n- **光伏**:排产指引下调,情绪偏弱、观望。\n\n## 风险提示\n跨季资金面、海外扰动;仓位控制在中性偏上,不追涨杀跌。",
  sections: [
    { key: "overview", title: "市场综述", content: "隔夜美股收涨,A50 高开;情绪偏多但未放量。", status: "ok", missing_reason: null, citations: [] },
    { key: "sectors", title: "板块聚焦", content: "半导体/白酒偏强,光伏观望。", status: "ok", missing_reason: null, citations: [] },
    { key: "risk", title: "风险提示", content: "跨季资金面 + 海外扰动。", status: "ok", missing_reason: null, citations: [] },
  ],
  missing_sections: [],
  citations: [
    { title: "北向资金连续 3 日净流入", source: "财联社", kind: "news" },
    { title: "隔夜美股收盘", source: "新华财经", kind: "news" },
  ],
  // FE-047 覆盖重构镜像(SECTOR-DIGEST-COVERAGE):每结构赛道恒有一条(12/12·sector=后端
  // rss_track 英文 key 非中文名)·status 五态·非 ready 带 reason(文案形同后端 _assemble_digests)。
  sector_digests: [
    { sector: "ai", status: "ready", points: [{ text: "算力补贴细则落地,服务器链订单预期上修。", cites: [2] }] },
    { sector: "semi", status: "ready", points: [{ text: "设备/材料招标放量,国产替代订单兑现中。", cites: [3] }] },
    { sector: "robot", status: "llm_omitted", reason: "模型两轮均未返回该赛道(质量哨兵)", points: [] },
    { sector: "auto", status: "ready", points: [{ text: "5 月销量同比 +18%,渗透率续升但价格战未消。", cites: [3] }, { text: "欧洲车企新一轮电池定点开标。", cites: [] }] },
    { sector: "energy", status: "no_actionable_signal", reason: "达标语料下模型诚实弃权", points: [] },
    { sector: "bio", status: "insufficient_news", reason: "近窗新闻 2 条(门槛 3)", points: [] },
    { sector: "space", status: "no_actionable_signal", reason: "达标语料下模型诚实弃权", points: [] },
    { sector: "security", status: "invalid_citations", reason: "2 条要点引用校验未过(幻觉 id/空 cites 整条丢)", points: [] },
    { sector: "tech", status: "ready", points: [{ text: "头部平台二季度指引上修,广告复苏延续。", cites: [2] }] },
    { sector: "consumer", status: "insufficient_news", reason: "近窗新闻 1 条(门槛 3)", points: [] },
    { sector: "macro", status: "no_actionable_signal", reason: "达标语料下模型诚实弃权", points: [] },
    { sector: "science", status: "insufficient_news", reason: "近窗新闻 0 条(门槛 3)", points: [] },
  ],
  // FE-046 两态 + FE-047 双覆盖率:structural 恒 12/12(代码保)·evidence_backed=ready 数(4)·llm_omitted 哨兵(1)。
  sector_digests_meta: {
    degraded: false,
    degrade_reasons: [],
    structural_coverage: { covered: 12, total: 12 },
    evidence_backed_coverage: { covered: 4, total: 12 },
    llm_omitted: 1,
  },
  // FE-049 三时间口径 + scope(PREMARKET-DATE-SEMANTICS):行情截至=上一已收盘交易日(非报告日)·
  // 新闻截至=生成时刻;latest 三级投递常态=调度产系统公共报告(scope: system)。
  report_dates: { report_date: "2026-06-26", market_data_as_of: "2026-06-25", news_cutoff_at: "2026-06-26T07:30:00+08:00" },
  scope: "system",
};

/** FE-046 故障降级态镜像(degraded:true·sector_digests 空·总失败早退径覆盖率 0/12 形同后端 _coverage_meta)。 */
export const premarketBriefDegradedFixture = {
  ...premarketBriefFixture,
  sector_digests: [],
  sector_digests_meta: {
    degraded: true,
    degrade_reasons: [{ stage: "sector_digest_llm", reason: "LLM call timeout after 60s" }],
    structural_coverage: { covered: 0, total: 12 },
    evidence_backed_coverage: { covered: 0, total: 12 },
    llm_omitted: 0,
  },
};

export const quantFactorCatalogFixture = {
  rows: [{ id: "mom_20", zoo: "price", nickname: "20日动量", guard_status: "admitted" }],
  total: 1,
  limit: 50,
  offset: 0,
  counts: { price: 1 },
};

export const portfolioValuationFixture = {
  details: [
    { ts_code: "600519.SH", pe_ttm: 28.4, pb: 9.1, valuation_percentile: 42, reason: ["低于行业中枢"], verdict: "合理" },
    { ts_code: "300750.SZ", pe_ttm: 18.2, pb: 3.4, valuation_percentile: 18, reason: ["超跌"], verdict: "便宜" },
    { ts_code: "601012.SH", pe_ttm: 11.5, pb: 1.2, valuation_percentile: 8, reason: ["历史低位"], verdict: "便宜" },
    { ts_code: "000333.SZ", pe_ttm: 13.8, pb: 2.6, valuation_percentile: 35, reason: [], verdict: "合理" },
  ],
  summary: { verdict_counts: { 便宜: 2, 合理: 2, 偏贵: 0 }, cheapest: [], most_expensive: [] },
  fetched_at: "2026-06-25T01:30:00Z",
};

export const factorConclusionsFixture = {
  horizon_days: 5,
  window_days: 60,
  items: [{ factor: "mom_20", label: "20日动量", win_rate: 0.58, mean_rank_ic: 0.04 }],
  strong_factors: [],
  weak_factors: [],
  errors: [],
};

export const recommendationRowFixture = {
  id: 1,
  ts_code: "600519.SH",
  action: "BUY",
  rationale: "估值合理 + 资金回流",
  status: "OPEN",
  recommended_at: "2026-06-25T01:30:00Z",
  reference_price: 1680,
  target_price: 1850,
};

export const recommendationStatsFixture = {
  total_evaluated: 10,
  success: 6,
  failed: 4,
  evaluated: 10,
  win_rate: 0.6,
  avg_return: 0.082,
};

export const reportReadinessFixture = {
  target_count: 1,
  targets: ["600519.SH"],
  repair: false,
  summary: { count: 1, ready: 1, blocked: 0, with_actions: 0, grades: { A: 1 } },
  items: [{ ts_code: "600519.SH", status: "ready", grade: "A", score: 0.92, can_generate: true, blocking_count: 0, blocking_keys: [], warning_count: 0, warning_keys: [], recommended_action_keys: [], data_quality_summary: { ok: 10, warn: 0, fail: 0 } }],
  repaired: [],
};

export const financialIndicatorFixture = {
  ts_code: "600519.SH",
  end_date: "20240331",
  ann_date: "20240428",
  roe: 32.1,
  grossprofit_margin: 91.5,
  eps: 18.2,
};

export const realtimeQuoteFixture = {
  ts_code: "600519.SH",
  name: "贵州茅台",
  price: 1724.5,
  pre_close: 1680,
  chg: 44.5,
  pct_chg: 2.65,
  quote_time: "2026-06-25T06:00:00Z",
  status: "OK",
};
