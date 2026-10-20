import { act, render } from "@testing-library/react";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MarketClockStore } from "@/lib/marketClock";
import { isMarketBoundaryRefreshQueryKey, MarketBoundaryRefresh } from "./marketBoundaryRefresh";

function ActiveQuery({ queryKey, fetcher }: { queryKey: readonly unknown[]; fetcher: () => Promise<unknown> }) {
  useQuery({ queryKey, queryFn: fetcher, staleTime: Infinity });
  return null;
}

function setVisibility(state: DocumentVisibilityState) {
  Object.defineProperty(document, "visibilityState", { configurable: true, value: state });
  document.dispatchEvent(new Event("visibilitychange"));
}

describe("市场边界定向刷新", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-07-20T09:29:59+08:00"));
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
  });

  afterEach(() => {
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
    vi.useRealTimers();
  });

  it.each([
    ["report", "premarket", "latest"],
    ["analytics", "market", "breadth"],
    ["market", "industry-fund-flow", { limit: 20 }],
    ["hot", "stocks", { limit: 10 }],
    ["hot", "concepts", null],
    ["news", { limit: 12 }],
    ["news", "holdings", { account_id: 7 }],
    ["quote", "intraday", "600519.SH"],
    ["quote", "fund-flow", "000001.SZ"],
    ["account", "overview", { account_id: 7 }],
    ["today", "summary", { account_id: 7 }],
  ])("白名单命中并保留动态参数 %j", (...queryKey) => {
    expect(isMarketBoundaryRefreshQueryKey(queryKey)).toBe(true);
  });

  it.each([
    ["auth", "me"],
    ["ops", "data-sync"],
    ["settings", "llm-profiles"],
    ["quant", "factor-bench-task", "alpha"],
    ["tasks", { limit: 20 }],
    ["reports", { limit: 50 }],
    ["watchlist", null],
    ["action-queue", "grouped"],
    ["events", "chains", { offset: 0 }],
    ["investment-accounts", "trades", null],
  ])("范围外 key fail-closed %j", (...queryKey) => {
    expect(isMarketBoundaryRefreshQueryKey(queryKey)).toBe(false);
  });

  it("每个 active key 边界只重取一次，inactive 只 stale，范围外零重取", async () => {
    const store = new MarketClockStore();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const breadth = vi.fn(async () => ({ ok: true }));
    const intraday = vi.fn(async () => ({ ok: true }));
    const auth = vi.fn(async () => ({ ok: true }));
    const inactive = vi.fn(async () => ({ ok: true }));
    await client.prefetchQuery({ queryKey: ["hot", "stocks", { limit: 10 }], queryFn: inactive, staleTime: Infinity });
    inactive.mockClear();

    render(
      <QueryClientProvider client={client}>
        <MarketBoundaryRefresh store={store} />
        <ActiveQuery queryKey={["analytics", "market", "breadth"]} fetcher={breadth} />
        <ActiveQuery queryKey={["quote", "intraday", "600519.SH"]} fetcher={intraday} />
        <ActiveQuery queryKey={["auth", "me"]} fetcher={auth} />
      </QueryClientProvider>,
    );
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(breadth).toHaveBeenCalledTimes(1);

    await act(async () => vi.advanceTimersByTimeAsync(1_000));
    await act(async () => { await Promise.resolve(); });
    expect(breadth).toHaveBeenCalledTimes(2);
    expect(intraday).toHaveBeenCalledTimes(2);
    expect(auth).toHaveBeenCalledTimes(1);
    expect(inactive).not.toHaveBeenCalled();
    expect(client.getQueryCache().find({ queryKey: ["hot", "stocks", { limit: 10 }], exact: true })?.state.isInvalidated).toBe(true);
    client.clear();
  });

  it.each([
    "2026-07-20T23:59:59+08:00",
    "2026-07-20T11:29:59+08:00",
    "2026-07-20T12:59:59+08:00",
    "2026-07-20T14:59:59+08:00",
  ])("真实 QueryClient 在 %s 边界只重取 active key 一次", async (start) => {
    vi.setSystemTime(new Date(start));
    const store = new MarketClockStore();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const fetcher = vi.fn(async () => ({ ok: true }));
    const view = render(
      <QueryClientProvider client={client}>
        <MarketBoundaryRefresh store={store} />
        <ActiveQuery queryKey={["account", "overview", { account_id: 7 }]} fetcher={fetcher} />
      </QueryClientProvider>,
    );
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(fetcher).toHaveBeenCalledTimes(1);
    await act(async () => vi.advanceTimersByTimeAsync(1_000));
    await act(async () => { await Promise.resolve(); });
    expect(fetcher).toHaveBeenCalledTimes(2);
    view.unmount();
    client.clear();
  });

  it("09:15 不刷业务 key；隐藏跨多边界恢复也只合并一次", async () => {
    vi.setSystemTime(new Date("2026-07-20T09:14:59+08:00"));
    const store = new MarketClockStore();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const fetcher = vi.fn(async () => ({ ok: true }));
    render(
      <QueryClientProvider client={client}>
        <MarketBoundaryRefresh store={store} />
        <ActiveQuery queryKey={["news", { limit: 12 }]} fetcher={fetcher} />
      </QueryClientProvider>,
    );
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(fetcher).toHaveBeenCalledTimes(1);
    await act(async () => vi.advanceTimersByTimeAsync(1_000));
    expect(fetcher).toHaveBeenCalledTimes(1);

    act(() => setVisibility("hidden"));
    vi.setSystemTime(new Date("2026-07-20T15:01:00+08:00"));
    act(() => setVisibility("visible"));
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(fetcher).toHaveBeenCalledTimes(2);
    client.clear();
  });
});
