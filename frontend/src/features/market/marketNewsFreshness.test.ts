import { describe, expect, it } from "vitest";
import { MARKET_NEWS_LIVE_SLA_MS, marketNewsFreshnessState } from "./marketNewsFreshness";

const NOW = new Date("2026-07-10T12:00:00+08:00").getTime();

describe("marketNewsFreshnessState", () => {
  it.each([
    ["恰 15 分钟", NOW - MARKET_NEWS_LIVE_SLA_MS, true],
    ["15 分钟加 1ms", NOW - MARKET_NEWS_LIVE_SLA_MS - 1, false],
    ["数月前", "2026-01-10T12:00:00+08:00", false],
    ["未来", NOW + 1, false],
    ["invalid", "not-a-date", false],
    ["null", null, false],
  ])("%s → live=%s", (_label, at, expected) => {
    expect(marketNewsFreshnessState(at, 0, NOW).live).toBe(expected);
  });

  it("pulse 仅允许 live 且位于前三行", () => {
    expect(marketNewsFreshnessState(NOW, 2, NOW)).toMatchObject({ live: true, pulse: true, tone: "live" });
    expect(marketNewsFreshnessState(NOW, 3, NOW)).toMatchObject({ live: true, pulse: false, tone: "live" });
    expect(marketNewsFreshnessState(NOW - MARKET_NEWS_LIVE_SLA_MS - 1, 0, NOW)).toMatchObject({ live: false, pulse: false, tone: "neutral" });
  });
});
