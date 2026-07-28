import { describe, expect, it } from "vitest";
import type { DailyQuoteRow } from "@/api/schemas/symbol";
import { DAILY_KLINE_LIMIT, dailyRowsToAscendingCandles, selectDailyRange } from "./symbolChartModel";

function descendingRows(count: number): DailyQuoteRow[] {
  return Array.from({ length: count }, (_, index) => {
    const date = new Date(Date.UTC(2025, 0, 1 + index));
    const tradeDate = date.toISOString().slice(0, 10);
    return { trade_date: tradeDate, open: index, high: index + 2, low: index - 1, close: index + 1 };
  }).reverse();
}

describe("SymbolChart 日 K 窗口", () => {
  it("请求上限覆盖最大 240 根窗口并留缓冲", () => {
    expect(DAILY_KLINE_LIMIT).toBeGreaterThan(240);
  });

  it.each([60, 120, 240])("倒序响应转升序后近 %i 根方向与根数正确", (range) => {
    const all = dailyRowsToAscendingCandles(descendingRows(DAILY_KLINE_LIMIT));
    const selected = selectDailyRange(all, range);

    expect(all).toHaveLength(DAILY_KLINE_LIMIT);
    expect(all.every((point, index) => index === 0 || point.time > all[index - 1].time)).toBe(true);
    expect(selected).toHaveLength(range);
    expect(selected[0].time).toBe(all[all.length - range].time);
    expect(selected.at(-1)?.time).toBe(all.at(-1)?.time);
  });

  it("OHLC 不完整的行逐点丢弃，不用 0 伪造蜡烛", () => {
    const rows = descendingRows(2);
    rows[0] = { ...rows[0], open: null };
    rows[1] = { ...rows[1], open: 123 };
    const candles = dailyRowsToAscendingCandles(rows);
    expect(candles).toHaveLength(1);
    expect(candles[0].open).toBe(123);
  });
});
