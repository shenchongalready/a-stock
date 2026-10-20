export type ValuationNumTone = "warn" | "info" | "none";

/** 高分位偏贵=warn，低分位低估=info，中段/无源=none。 */
export function pctileTone(percentile?: number | null): ValuationNumTone {
  if (typeof percentile !== "number") return "none";
  return percentile >= 60 ? "warn" : percentile <= 40 ? "info" : "none";
}

/** 估值 verdict 只使用状态色，永不返回涨跌色。 */
export function valuationTone(verdict?: string | null): ValuationNumTone {
  if (verdict) {
    if (/便宜|低估|underval/i.test(verdict)) return "info";
    if (/偏贵|高估|overval/i.test(verdict)) return "warn";
  }
  return "none";
}

export function valuationBadgeTone(verdict?: string | null): "warn" | "info" | "neutral" {
  const tone = valuationTone(verdict);
  return tone === "warn" ? "warn" : tone === "info" ? "info" : "neutral";
}
