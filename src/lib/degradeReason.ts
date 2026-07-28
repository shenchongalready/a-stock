/**
 * 上游降级 reason → 中文结构化文案(签名复评④:诚实降级 = 中文摘要 + 技术详情折叠,非裸英文 raw dump)。
 * 词表按错误串特征归类;不认识的归「数据源暂时不可用」——原始串由调用方折叠展示,不丢证据。
 */
export function degradeReason(raw: string | null | undefined): string {
  const s = (raw ?? "").toLowerCase();
  if (!s) return "数据源暂时不可用";
  if (/timeout|timed?[ _-]?out/.test(s)) return "上游响应超时";
  if (/rate.?limit|429|too many/.test(s)) return "上游限流,稍后自动恢复";
  if (/503|unavailable|maintenance|down/.test(s)) return "数据源暂不可用";
  if (/404|not found|no data/.test(s)) return "数据源无本标的数据";
  if (/401|403|forbidden|unauthorized|token/.test(s)) return "数据源鉴权失败";
  if (/parse|format|json|decode|schema/.test(s)) return "上游数据解析失败";
  if (/network|connection|refused|dns|unreachable/.test(s)) return "网络连接失败";
  return "数据源暂时不可用";
}
