/**
 * FE-7 P1 定向新闻(K-5 终态=降级方案):`GET /news?ts_code=&match_method=targeted_fetch`。
 * 前置核(news/query.py:77-101):响应 `SELECT a.*`——**item 不带 match_method/链接 confidence**(仅作
 * news_stock_links EXISTS 过滤)→ 定向语义靠**查询上下文**(本查询返回的全为定向),块级「定向」徽标;
 * 行级关联强度档(≥0.9/≥0.85,CONTRACT-FINAL K-5)因响应无 confidence 字段暂不可做,登记待后端投影。
 */

export const TARGETED_MATCH_METHOD = "targeted_fetch";

/**
 * 定向新闻查询参数组装(纯函数,可测):match_method 常量防漂移;ts_code 仅有值才带。
 * ⚠️ FE-HANDOFF-040:`theme` 与 `match_method` 不可组合——后端显式返 400(此前静默吞参已修);
 * 如需「主题内按渠道过滤」回 BE-HANDOFF 让后端加 theme 路径 EXISTS 支持,勿在此叠 theme。
 */
export function targetedNewsParams(tsCode?: string | null, limit = 5): Record<string, unknown> {
  return {
    match_method: TARGETED_MATCH_METHOD,
    limit,
    ...(tsCode ? { ts_code: tsCode } : {}),
  };
}
