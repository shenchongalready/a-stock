/** 市场页 MSW(/hot/stocks·/hot/concepts·/events/chains);已对齐 FE-HANDOFF-031 真 shape。 */

// 批5:concept_tags[](无 industry → 标签用概念,不伪造行业);Codex 核真字段。
/** MSW-MIRROR ⑩真 shape:data={items,fetched_at}(旧裸数组);行补 code、market_flag、hot_rank_chg、analyse_title、analyse、is_strong、reason_tags、industry。 */
export const hotStocksFixture = {
  items: [
    { order: 1, ts_code: "300750.SZ", code: "300750", name: "宁德时代", market_flag: 0, hot_score: 98520, pct_chg: -3.43, hot_rank_chg: 2, popularity_tag: "人气榜首", concept_tags: ["固态电池", "储能"], analyse_title: null, analyse: null, is_strong: false, reason_tags: ["业绩预增"], industry: "电池" },
    { order: 2, ts_code: "600519.SH", code: "600519", name: "贵州茅台", market_flag: 1, hot_score: 87340, pct_chg: 1.24, hot_rank_chg: 0, popularity_tag: "连续上榜", concept_tags: ["白酒", "消费"], analyse_title: null, analyse: null, is_strong: true, reason_tags: ["高股息"], industry: "白酒" },
    { order: 3, ts_code: "601127.SH", code: "601127", name: "赛力斯", market_flag: 1, hot_score: 76210, pct_chg: 6.81, hot_rank_chg: 5, popularity_tag: "飙升", concept_tags: ["华为汽车", "智能驾驶"], analyse_title: null, analyse: null, is_strong: true, reason_tags: ["销量超预期"], industry: "汽车整车" },
    { order: 4, ts_code: "688256.SH", code: "688256", name: "寒武纪", market_flag: 1, hot_score: 71880, pct_chg: 4.12, hot_rank_chg: 1, popularity_tag: "人气", concept_tags: ["AI 芯片", "算力"], analyse_title: null, analyse: null, is_strong: false, reason_tags: ["算力订单"], industry: "半导体" },
    { order: 5, ts_code: "002594.SZ", code: "002594", name: "比亚迪", market_flag: 0, hot_score: 65440, pct_chg: -0.92, hot_rank_chg: -2, popularity_tag: "人气", concept_tags: ["新能源车"], analyse_title: null, analyse: null, is_strong: false, reason_tags: [], industry: "汽车整车" },
    { order: 6, ts_code: "601899.SH", code: "601899", name: "紫金矿业", market_flag: 1, hot_score: 58120, pct_chg: 2.35, hot_rank_chg: 3, popularity_tag: "人气", concept_tags: ["黄金", "有色"], analyse_title: null, analyse: null, is_strong: false, reason_tags: ["金价新高"], industry: "有色金属" },
  ],
  fetched_at: "2026-07-14T13:35:00+08:00",
};

/** MSW-MIRROR ⑩真 shape:data={items,fetched_at};concept 行=4 键 {concept,count,stocks,avg_pct_chg}(旧 code/hot_score 为臆造键,删)。 */
export const hotConceptsFixture = {
  items: [
    { concept: "AI 算力", count: 86, avg_pct_chg: 2.84, stocks: [
      { ts_code: "688256.SH", name: "寒武纪", pct_chg: 4.12, popularity_tag: "人气" },
      { ts_code: "000977.SZ", name: "浪潮信息", pct_chg: 3.1, popularity_tag: null },
    ] },
    { concept: "华为汽车", count: 42, avg_pct_chg: 3.62, stocks: [
      { ts_code: "601127.SH", name: "赛力斯", pct_chg: 6.81, popularity_tag: "飙升" },
    ] },
    { concept: "固态电池", count: 35, avg_pct_chg: -1.12, stocks: [
      { ts_code: "300750.SZ", name: "宁德时代", pct_chg: -3.43, popularity_tag: "人气榜首" },
    ] },
  ],
  fetched_at: "2026-07-14T13:35:00+08:00",
};

export const eventChainsFixture = {
  rows: [
    {
      id: "chain-ai-compute",
      confidence: 0.78,
      narrative: {
        impact_level: "强",
        name: "国产 AI 算力扩产链",
        category: "科技产业",
        narrative: "大模型推理需求超预期 + 海外算力受限,国产 GPU/配套供应链订单加速兑现,资金沿『芯片→服务器→液冷』扩散。",
        summary: "催化密集、龙头放量,但估值已高、需关注兑现节奏。",
      },
      catalysts: [
        {
          event_type: "订单",
          title: "寒武纪获大额推理芯片订单",
          time: "2026-06-25",
          confidence: 0.82,
          targets: [
            // FE-5(K-4):一有映射(标注)一 legacy null(不标注)——镜像存量常态。
            { ts_code: "688256.SH", stock_name: "寒武纪", impact_direction: "利好", mapping_id: 101, mapping_confidence: 0.82 },
            { ts_code: "300474.SZ", stock_name: "景嘉微", impact_direction: "利好", mapping_id: null, mapping_confidence: null },
          ],
        },
        {
          event_type: "政策",
          title: "地方算力补贴细则落地",
          time: "2026-06-24",
          confidence: 0.61,
          targets: [{ ts_code: "000977.SZ", stock_name: "浪潮信息", impact_direction: "利好" }],
        },
      ],
    },
    {
      id: "chain-huawei-auto",
      confidence: 0.64,
      narrative: {
        impact_level: "中",
        name: "华为汽车放量链",
        narrative: "鸿蒙智行新车型交付爬坡,产业链零部件与渠道伙伴受益,情绪向智能驾驶扩散。",
        summary: "交付数据驱动,需验证持续性。",
      },
      catalysts: [
        {
          event_type: "销量",
          title: "赛力斯月交付创新高",
          time: "2026-06-23",
          confidence: 0.7,
          targets: [{ ts_code: "601127.SH", stock_name: "赛力斯", impact_direction: "利好" }],
        },
      ],
    },
  ],
  total: 42,
  limit: 20,
  offset: 0,
  generated_at: "2026-07-14T13:36:00+08:00",
};

/** FE-AUDIT-007A:覆盖态/空值态仅供 story 与单测，不改变共享 handler 的业务样本。 */
export const marketBreadthCoverageFixtures = {
  ok: {
    advancing: 3120,
    declining: 1680,
    unchanged: 180,
    limit_up: 82,
    limit_down: 7,
    total: 4980,
    trade_date: "2026-07-18",
    limit_rows: 4980,
    limit_data_status: "ok" as const,
  },
  partial: {
    advancing: 3120,
    declining: 1680,
    unchanged: 180,
    limit_up: 41,
    limit_down: 3,
    total: 4980,
    trade_date: "2026-07-18",
    limit_rows: 2460,
    limit_data_status: "partial" as const,
  },
  missing: {
    advancing: 3120,
    declining: 1680,
    unchanged: 180,
    limit_up: 0,
    limit_down: 0,
    total: 4980,
    trade_date: "2026-07-18",
    limit_rows: 0,
    limit_data_status: "missing" as const,
  },
};

export const industryFundFlowAmountFixture = [
  { code: "NULL", name: "净额缺失板块", main_net_amt: null, main_net_pct: null },
  { code: "ZERO", name: "净额为零板块", main_net_amt: 0, main_net_pct: 0 },
  { code: "POS", name: "真实流入板块", main_net_amt: 86_000_000, main_net_pct: 1.8 },
];
