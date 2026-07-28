/**
 * FE-QA-BENCHNAME:指数 ts_code → 人读中文名(真后端 backtest.benchmark 无 name,基准身份在 ts_code → 前端自解)。
 * 未知非空 ts_code 原样返回(不伪造名);空 → undefined(调用方兜底)。按需补词表。
 */
const INDEX_NAME: Record<string, string> = {
  "000300.SH": "沪深300",
  "000905.SH": "中证500",
  "000852.SH": "中证1000",
  "000016.SH": "上证50",
  "000001.SH": "上证指数",
  "399001.SZ": "深证成指",
  "399006.SZ": "创业板指",
  "000688.SH": "科创50",
};

export function indexName(tsCode?: string | null): string | undefined {
  const s = (tsCode ?? "").trim();
  if (!s) return undefined;
  return INDEX_NAME[s.toUpperCase()] ?? s;
}
