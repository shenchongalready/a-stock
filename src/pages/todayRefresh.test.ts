import { describe, expect, it } from "vitest";
import { isTodayRefreshQueryKey } from "./todayRefresh";

describe("Today 手动刷新查询白名单", () => {
  it.each([
    [["account", "overview", null]],
    [["action-queue", "grouped"]],
    [["action-queue", { status: "pending" }]],
    [["watchlist", null]],
    [["investment-accounts", "positions", null]],
    [["market", "industry-fund-flow", null]],
    [["report", "premarket", "latest"]],
    [["trade-plans", { status: "DRAFT" }]],
    [["trade-plans", { status: "ACTIVE" }]],
    [["analytics", "market", "breadth"]],
    [["news", "holdings", null]],
    [["news", { match_method: "targeted_fetch", limit: 3 }]],
    [["news", { limit: 12 }]],
    [["reports", { limit: 5 }]],
  ])("命中今日固定查询 %j", (key) => {
    expect(isTodayRefreshQueryKey(key, false)).toBe(true);
  });

  it.each([
    ["quote", "realtime", ["000001.SH"]],
    ["market", "daily-quotes-batch", ["600519.SH"]],
    ["technical", "signals", "600519.SH"],
  ])("动态 code 族只命中当前活跃实例 %j", (...key) => {
    expect(isTodayRefreshQueryKey(key, true)).toBe(true);
    expect(isTodayRefreshQueryKey(key, false)).toBe(false);
  });

  it.each([
    [["auth", "me"]],
    [["ops", "status"]],
    [["themes", null]],
    [["reports", { limit: 50 }]],
    [["reports", "stock", "600519.SH"]],
    [["news", { limit: 40 }]],
    [["news", { ts_code: "600519.SH", limit: 10 }]],
    [["trade-plans", { status: "FILLED" }]],
    [["action-queue", { status: "done" }]],
    [["investment-accounts"]],
  ])("不命中无关缓存 %j", (key) => {
    expect(isTodayRefreshQueryKey(key, true)).toBe(false);
  });
});
