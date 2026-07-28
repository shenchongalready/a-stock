/**
 * 财务精确同比(P2):从 financial-trends `series[]` 期对齐算真同比%。
 * 后端无现成 yoy → 找最新期 + 去年同期(`end_date` 月日相同、年份 -1;年报 12-31 / 季报 03-31 同季对齐),
 * 同比% = (latest - prior) / |prior| × 100;**负/零基数或无同期 → null**(失真则退趋势方向、不伪造)。
 */

type Series = Array<Record<string, unknown>>;

/** end_date(如 "20260331" / "2026-03-31")→ 8 位 YYYYMMDD;不合法返 null。 */
function normDate(v: unknown): string | null {
  if (v == null) return null;
  const digits = String(v).replace(/\D/g, "");
  return digits.length === 8 ? digits : null;
}

/** 取行内某指标数值(number 或数字字符串);缺/非数返 null。 */
function numAt(row: Record<string, unknown>, key: string): number | null {
  const v = row[key];
  if (typeof v === "number") return Number.isFinite(v) ? v : null;
  if (typeof v === "string" && v.trim() !== "") {
    const n = Number(v);
    return Number.isFinite(n) ? n : null;
  }
  return null;
}

/**
 * 精确同比%(找不到同期 / 基数≤0 → null)。
 * @param series financial-trends.series[](各期原始值,含 end_date)
 * @param key    指标键(roe / netprofit_margin / eps …)
 */
export function yoyFromSeries(series: Series | null | undefined, key: string): number | null {
  if (!Array.isArray(series) || series.length === 0) return null;
  // 仅保留有合法 end_date + 该指标数值的期。
  const rows = series
    .map((r) => ({ date: normDate(r.end_date), value: numAt(r, key) }))
    .filter((r): r is { date: string; value: number } => r.date != null && r.value != null);
  if (rows.length === 0) return null;

  // 最新期 = end_date 最大。
  const latest = rows.reduce((a, b) => (b.date > a.date ? b : a));
  const latestYear = Number(latest.date.slice(0, 4));
  const mmdd = latest.date.slice(4); // 月日(季/年对齐)
  const priorDate = `${latestYear - 1}${mmdd}`;
  const prior = rows.find((r) => r.date === priorDate);
  if (!prior) return null; // 无去年同期

  if (prior.value <= 0) return null; // 负/零基数,同比%失真
  return ((latest.value - prior.value) / Math.abs(prior.value)) * 100;
}
