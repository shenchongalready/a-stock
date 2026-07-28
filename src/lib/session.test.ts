import { describe, it, expect } from "vitest";
import { getMarketSessionState, isRealtimePolling, SESSION_META } from "./session";

// 上海为 UTC+8 无 DST;用 UTC 时刻精确触发各时段。2026-06-25 周四、2026-06-27 周六。
const at = (utc: string) => new Date(utc);

describe("getMarketSessionState", () => {
  it("周末", () => {
    expect(getMarketSessionState(at("2026-06-27T03:00:00Z"))).toBe("weekend"); // 周六 11:00
  });
  it("开盘前 < 9:15", () => {
    expect(getMarketSessionState(at("2026-06-25T01:00:00Z"))).toBe("pre-market"); // 周四 09:00
  });
  it("集合竞价 9:15–9:30", () => {
    expect(getMarketSessionState(at("2026-06-25T01:20:00Z"))).toBe("pre-open"); // 09:20
  });
  it("连续交易(上午)", () => {
    expect(getMarketSessionState(at("2026-06-25T02:00:00Z"))).toBe("open"); // 10:00
  });
  it("午休 11:30–13:00", () => {
    expect(getMarketSessionState(at("2026-06-25T04:00:00Z"))).toBe("lunch"); // 12:00
  });
  it("连续交易(下午)", () => {
    expect(getMarketSessionState(at("2026-06-25T06:00:00Z"))).toBe("open"); // 14:00
  });
  it("收盘后 >= 15:00", () => {
    expect(getMarketSessionState(at("2026-06-25T07:30:00Z"))).toBe("after-hours"); // 15:30
  });
});

describe("isRealtimePolling", () => {
  it("连续交易 / 集合竞价应轮询", () => {
    expect(isRealtimePolling("open")).toBe(true);
    expect(isRealtimePolling("pre-open")).toBe(true);
  });
  it("午休 / 收盘 / 周末不轮询", () => {
    expect(isRealtimePolling("lunch")).toBe(false);
    expect(isRealtimePolling("after-hours")).toBe(false);
    expect(isRealtimePolling("weekend")).toBe(false);
  });
});

describe("SESSION_META · 时段标签表(T1-04 双表收编)", () => {
  it("六时段键完备,label 非空;live 仅 open/pre-open", () => {
    const states = ["weekend", "pre-market", "pre-open", "open", "lunch", "after-hours"] as const;
    for (const s of states) {
      expect(SESSION_META[s].label.length).toBeGreaterThan(0);
      expect(SESSION_META[s].live).toBe(s === "open" || s === "pre-open");
    }
  });
});
