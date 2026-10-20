import type { CandlePoint } from "@/components/charts/SuperChart";
import type { DailyQuoteRow } from "@/api/schemas/symbol";
import { dayTime } from "@/lib/chartTime";

/** 覆盖最大 240 根窗口并留 20 根 MA/交易日缓冲;后端默认 30 不足以支撑区间切换。 */
export const DAILY_KLINE_LIMIT = 260;

export const DAILY_RANGES: { label: string; n: number }[] = [
  { label: "近3月", n: 60 },
  { label: "近6月", n: 120 },
  { label: "近1年", n: 240 },
  { label: "全部", n: Infinity },
];

/** 后端日 K 按 trade_date DESC 返回;图表/MA 必须统一转成时间升序。 */
export function dailyRowsToAscendingCandles(rows: DailyQuoteRow[]): CandlePoint[] {
  return rows
    .filter((row) => row.open != null && row.high != null && row.low != null && row.close != null)
    .map((row) => ({
      time: dayTime(row.trade_date),
      open: row.open as number,
      high: row.high as number,
      low: row.low as number,
      close: row.close as number,
    }))
    .reverse();
}

/** 升序序列从尾部取最近 N 根;Infinity 保留全部。 */
export function selectDailyRange(candles: CandlePoint[], rangeN: number): CandlePoint[] {
  return rangeN === Infinity ? candles : candles.slice(-rangeN);
}
