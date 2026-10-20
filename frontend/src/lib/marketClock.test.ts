import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MarketClockStore, nextMarketBoundaryAfter } from "./marketClock";

function setVisibility(state: DocumentVisibilityState) {
  Object.defineProperty(document, "visibilityState", { configurable: true, value: state });
  document.dispatchEvent(new Event("visibilitychange"));
}

describe("MarketClockStore 单一上海边界源", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-07-20T09:14:59+08:00"));
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
  });

  afterEach(() => {
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
    vi.useRealTimers();
  });

  it("周末仍保持休市，下一边界按上海时刻计算", () => {
    const saturday = new Date("2026-07-25T11:00:00+08:00").getTime();
    const next = nextMarketBoundaryAfter(saturday);
    expect(new Date(next.atMs).toISOString()).toBe("2026-07-25T03:30:00.000Z");

    vi.setSystemTime(saturday);
    const store = new MarketClockStore();
    const unsubscribe = store.subscribe(() => {});
    expect(store.getSnapshot().session).toBe("weekend");
    unsubscribe();
  });

  it("09:15 只推进 session，09:30 才发一次刷新事件", async () => {
    const store = new MarketClockStore();
    const listener = vi.fn();
    const unsubscribe = store.subscribe(listener);
    expect(vi.getTimerCount()).toBe(1);

    await vi.advanceTimersByTimeAsync(1_000);
    expect(store.getSnapshot()).toMatchObject({ session: "pre-open", boundary: "auction", refreshRevision: 0 });
    expect(listener).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(15 * 60_000);
    expect(store.getSnapshot()).toMatchObject({ session: "open", boundary: "open", refreshRevision: 1 });
    expect(listener).toHaveBeenCalledTimes(2);
    expect(vi.getTimerCount()).toBe(1);
    unsubscribe();
    expect(vi.getTimerCount()).toBe(0);
  });

  it.each([
    ["2026-07-20T23:59:59+08:00", "pre-market", "midnight"],
    ["2026-07-20T11:29:59+08:00", "lunch", "morning-close"],
    ["2026-07-20T12:59:59+08:00", "open", "afternoon-open"],
    ["2026-07-20T14:59:59+08:00", "after-hours", "close"],
  ] as const)("%s 跨界只发布一次", async (start, session, boundary) => {
    vi.setSystemTime(new Date(start));
    const store = new MarketClockStore();
    const listener = vi.fn();
    const unsubscribe = store.subscribe(listener);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(store.getSnapshot()).toMatchObject({ session, boundary, refreshRevision: 1 });
    expect(listener).toHaveBeenCalledTimes(1);
    unsubscribe();
  });

  it("隐藏跨多个边界时清 timer，恢复只合并一次刷新", () => {
    vi.setSystemTime(new Date("2026-07-20T09:20:00+08:00"));
    const store = new MarketClockStore();
    const listener = vi.fn();
    const unsubscribe = store.subscribe(listener);

    setVisibility("hidden");
    expect(vi.getTimerCount()).toBe(0);
    vi.setSystemTime(new Date("2026-07-20T15:01:00+08:00"));
    setVisibility("visible");

    expect(listener).toHaveBeenCalledTimes(1);
    expect(store.getSnapshot()).toMatchObject({ session: "after-hours", boundary: "resume", refreshRevision: 1 });
    expect(vi.getTimerCount()).toBe(1);
    unsubscribe();
  });

  it("50 次挂卸后 subscriber/listener/timer 回到基线", () => {
    const add = vi.spyOn(document, "addEventListener");
    const remove = vi.spyOn(document, "removeEventListener");
    const store = new MarketClockStore();
    for (let index = 0; index < 50; index += 1) {
      const unsubscribe = store.subscribe(() => {});
      expect(vi.getTimerCount()).toBe(1);
      unsubscribe();
      expect(vi.getTimerCount()).toBe(0);
    }
    expect(add.mock.calls.filter(([type]) => type === "visibilitychange")).toHaveLength(50);
    expect(remove.mock.calls.filter(([type]) => type === "visibilitychange")).toHaveLength(50);
  });

  it("多个消费者共享同一个下一边界 timeout", () => {
    const store = new MarketClockStore();
    const unsubscribers = Array.from({ length: 20 }, () => store.subscribe(() => {}));
    expect(vi.getTimerCount()).toBe(1);
    unsubscribers.forEach((unsubscribe) => unsubscribe());
    expect(vi.getTimerCount()).toBe(0);
  });
});
