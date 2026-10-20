import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider, QueryObserver } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { deferred } from "@/test/asyncScenario";
import { useAddThemeMembersToPool, useAddWatchlistBatch, useUpdateWatchlistEntry } from "./watchlist";

function harness() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  return { client, wrapper };
}

function response(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

function invalidatedKeys(spy: { mock: { calls: unknown[][] } }) {
  return spy.mock.calls.map((call) => (call[0] as { queryKey?: readonly unknown[] } | undefined)?.queryKey);
}

describe("watchlist 入池生命周期失效", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("批量入池成功同时刷新 watchlist 与 action-queue", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => response({ created: 1, skipped: [] })));
    const { client, wrapper } = harness();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const { result } = renderHook(() => useAddWatchlistBatch(), { wrapper });
    await act(async () => {
      await result.current.mutateAsync({ items: [{ ts_code: "600519.SH", source: "MANUAL" }] });
    });
    expect(invalidatedKeys(invalidate)).toEqual([["watchlist"], ["action-queue"]]);
  });

  it("归档/备注写成功按同一顺序刷新两族", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => response({ id: 9 })));
    const { client, wrapper } = harness();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const { result } = renderHook(() => useUpdateWatchlistEntry(), { wrapper });
    await act(async () => {
      await result.current.mutateAsync({ id: 9, note: "继续观察" });
    });
    expect(invalidatedKeys(invalidate)).toEqual([["watchlist"], ["action-queue"]]);
  });

  it("原 Watchlist 写口不等待两族活跃重取即可结算", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => response({ created: 1, skipped: [] })));
    const { client, wrapper } = harness();
    client.setQueryData(["watchlist", null], []);
    client.setQueryData(["action-queue", "active"], []);
    const watchRefetch = deferred<unknown[]>();
    const actionRefetch = deferred<unknown[]>();
    const watchFetch = vi.fn(() => watchRefetch.promise);
    const actionFetch = vi.fn(() => actionRefetch.promise);
    const watchObserver = new QueryObserver(client, {
      queryKey: ["watchlist", null], queryFn: watchFetch, staleTime: Infinity,
    });
    const actionObserver = new QueryObserver(client, {
      queryKey: ["action-queue", "active"], queryFn: actionFetch, staleTime: Infinity,
    });
    const releaseWatchObserver = watchObserver.subscribe(() => undefined);
    const releaseActionObserver = actionObserver.subscribe(() => undefined);
    const { result } = renderHook(() => useAddWatchlistBatch(), { wrapper });
    await act(async () => {
      await result.current.mutateAsync({ items: [{ ts_code: "600519.SH", source: "MANUAL" }] });
    });
    expect(watchFetch).toHaveBeenCalledTimes(1);
    expect(actionFetch).toHaveBeenCalledTimes(1);
    expect(result.current.isPending).toBe(false);
    watchRefetch.resolve([]);
    actionRefetch.resolve([]);
    releaseWatchObserver();
    releaseActionObserver();
  });

  it("主题有成员入池成功刷新两族；空主题不做伪失效", async () => {
    let members: unknown[] = [{ id: 1, theme_id: 7, ts_code: "600519.SH", stock_name: "贵州茅台" }];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input instanceof Request ? input.url : input);
      return url.includes("/members") ? response(members) : response({ created: 1, skipped: [] });
    }));
    const first = harness();
    const invalidate = vi.spyOn(first.client, "invalidateQueries");
    const hook = renderHook(() => useAddThemeMembersToPool(), { wrapper: first.wrapper });
    await act(async () => {
      await hook.result.current.mutateAsync({ themeId: 7 });
    });
    expect(invalidatedKeys(invalidate)).toEqual([["watchlist"], ["action-queue"]]);
    hook.unmount();

    members = [];
    const second = harness();
    const emptyInvalidate = vi.spyOn(second.client, "invalidateQueries");
    const emptyHook = renderHook(() => useAddThemeMembersToPool(), { wrapper: second.wrapper });
    await act(async () => {
      expect(await emptyHook.result.current.mutateAsync({ themeId: 8 })).toBeNull();
    });
    expect(emptyInvalidate).not.toHaveBeenCalled();
  });
});
