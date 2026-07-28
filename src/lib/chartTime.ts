import type { Time } from "lightweight-charts";

/**
 * 日线 trade_date(YYYYMMDD / YYYY-MM-DD)→ lightweight-charts business day。
 * T1-03:原 5 处 `dayTime` + SymbolChart `dailyTime` 逐字节同,收编一处;输出等价不动。
 */
export function dayTime(v: string): Time {
  const d = v.replace(/-/g, "");
  return (d.length === 8 ? `${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6, 8)}` : v) as unknown as Time;
}
