/**
 * 风险/严重度判断色(§2.3 判断维度色红线·2026-07-11 泛化):**风险维度禁涨跌色系**——
 * 高风险/严重 = warn(琥珀警示)· 低风险/轻微 = info(中性蓝)· 中档/未知 = 中性。
 * 永不返回 bull/bear/auto(涨跌色只留价格方向)。
 * 收编原四处私有词表(SymbolHeader.riskBadgeTone / EventTab.riskTone /
 * PortfolioRisk.levelTone / DecisionBias.sevTone),词表取并集;
 * 字母评级(A–F)用**首字符锚定**判档——原 `[D-F]` 裸正则会误命中 "medium" 里的 d/e。
 */
export function riskBadgeTone(level?: string | null): "warn" | "info" | "neutral" {
  const s = (level ?? "").trim();
  if (!s) return "neutral";
  if (/高|重大|严重|差|high/i.test(s)) return "warn";
  if (/低|轻微|稳健|优|low/i.test(s)) return "info";
  if (/中|medium/i.test(s)) return "neutral";
  if (/^[d-f]/i.test(s)) return "warn";
  if (/^[a-b]/i.test(s)) return "info";
  return "neutral";
}
