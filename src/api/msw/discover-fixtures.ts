/** 发现 P2-7 MSW(screener/themes/groups;待合批 CONTRACT-SYNC)。 */

// 批6:镜像真库 x_claw_configured=false(smoke FAIL)→ 前端诚实占位「选股服务未配置」,不造假选股结果(批4 教训)。
// FE-1:换 SUCCESS 演示态(契约内字段;E2E 发现→候选走通)。未配置态(status:FAIL/x_claw_configured:false)
// 组件占位分支仍在(批6),真环境未配时照旧诚实降级——两态皆真,fixture 取 configured 态。
/** MSW-MIRROR ⑨真失败态(RAW 逐字镜像·2026-07-14):x_claw 已配置但 token 失效 → status=NEED_CONFIG
 * (非 x_claw_configured:false)——前端须显「配置失效 + 真 error」而非「无匹配结果」。 */
export const screenerNeedConfigFixture = {
  query: "白酒龙头",
  items: [],
  status: "NEED_CONFIG",
  error: "Access_Token is expired or ilegal.",
  x_claw_configured: true,
  fetched_at: "2026-07-14T14:21:54",
};

export const screenerResponseFixture = {
  query: "PE<30 且 ROE>15% 的白酒龙头",
  status: "SUCCESS",
  x_claw_configured: true,
  error: null,
  columns: ["pe", "roe"],
  items: [
    { ts_code: "600519.SH", name: "贵州茅台", pe: 24.8, roe: 28.5 },
    { ts_code: "000858.SZ", name: "五粮液", pe: 18.2, roe: 22.1 },
    { ts_code: "600809.SH", name: "山西汾酒", pe: 26.3, roe: 30.4 },
  ],
};

// 批6 Codex 核:id/slug/name/kind/description/category;**无 member_count / 无主题层 pct**(不造假值)。
// FE-CONSUME-001 f(BE-013 ㉒·已合):加 member_count(成分数)+ avg_pct_chg(全成员均值·percent)。
export const themesFixture = [
  { id: 1, slug: "ai-compute", name: "AI 算力", category: "科技", kind: "SYSTEM", status: "ACTIVE", description: "算力芯片→服务器→液冷全链条主题。", sort_order: 10, member_count: 42, avg_pct_chg: 2.14 },
  { id: 3, slug: "my-dividend", name: "我的高股息池", category: "自定义", kind: "USER", status: "ACTIVE", description: "自建:股息率 > 3% 的低波蓝筹。", sort_order: 100, member_count: 15, avg_pct_chg: 0.42 },
];

/** K-31：AUTO 只存在于独立 ADMIN 候选端点，普通 /themes fixture 固定零 AUTO。 */
export const autoThemeCandidatesFixture = [
  { id: 202, slug: "robotics-auto", name: "人形机器人", category: "高端制造", kind: "AUTO", status: "ACTIVE", description: "关节、丝杠、传感器与整机候选链。", sort_order: 20, member_count: 18, avg_pct_chg: 1.26 },
  { id: 201, slug: "solid-battery-auto", name: "固态电池", category: "新能源", kind: "AUTO", status: "ACTIVE", description: "固态电解质与电池材料候选链。", sort_order: 30, member_count: 0, avg_pct_chg: null },
  { id: 200, slug: "satellite-auto", name: "商业航天", category: "先进产业", kind: "AUTO", status: "ACTIVE", description: "卫星制造、发射与地面设备候选链。", sort_order: 40, member_count: 12, avg_pct_chg: -0.48 },
];
export const autoThemeCandidatePageFixture = {
  rows: autoThemeCandidatesFixture,
  total: autoThemeCandidatesFixture.length,
  limit: 50,
  offset: 0,
};

// FE-1:/themes/{id}/members(themeMemberSchema:theme_id/ts_code/stock_name/weight)——整题成分入池取数。
export const themeMembersFixture = [
  { id: 11, theme_id: 1, ts_code: "688256.SH", stock_name: "寒武纪", weight: 0.18, source: "MANUAL", note: null },
  { id: 12, theme_id: 1, ts_code: "002371.SZ", stock_name: "北方华创", weight: 0.15, source: "MANUAL", note: null },
  { id: 13, theme_id: 1, ts_code: "300750.SZ", stock_name: "宁德时代", weight: 0.08, source: "MANUAL", note: null }, // 已在池 → batch skip 演示幂等
  { id: 14, theme_id: 2, ts_code: "601127.SH", stock_name: "赛力斯", weight: 0.22, source: "MANUAL", note: null },
];

// 批6 Codex 核:id/name/kind/theme_id;**无 pnl/count/desc**(数量前端从 watchlist group_id 聚合)。
export const watchlistGroupsFixture = [
  { id: 1, name: "核心持仓", description: null, kind: "CUSTOM", theme_id: null, sort_order: 10, status: "ACTIVE" },
  { id: 2, name: "AI 观察", description: "跟踪算力主题", kind: "THEME", theme_id: 1, sort_order: 20, status: "ACTIVE" },
  { id: 3, name: "高股息", description: null, kind: "THEME", theme_id: 3, sort_order: 30, status: "ACTIVE" },
];
