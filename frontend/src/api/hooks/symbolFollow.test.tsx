import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider, QueryObserver } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import { createRequestLedger, deferred } from "@/test/asyncScenario";
import { useSymbolFollow } from "./symbolFollow";
import { SymbolFollowButton } from "@/features/symbol/SymbolFollowButton";

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("sonner", () => ({ toast }));

function makeClient(rows: unknown[] = []) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  client.setQueryData(["watchlist", null], rows);
  return client;
}

function wrapperFor(client: QueryClient) {
  return ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

function response(body: unknown = {}) {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

describe("useSymbolFollow", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it("未关注单击 POST 真 body，成功后失效 watchlist + action-queue", async () => {
    const calls: Array<{ url: string; method: string; body?: unknown }> = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input instanceof Request ? input.url : input), method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : undefined });
      return response([]);
    }));
    const client = makeClient();
    const invalidations = vi.spyOn(client, "invalidateQueries");
    const { result } = renderHook(() => useSymbolFollow("600519.SH", "贵州茅台"), { wrapper: wrapperFor(client) });

    await act(async () => result.current.follow());

    const post = calls.find((call) => call.method === "POST")!;
    expect(post.url).toContain("/watchlist");
    expect(post.body).toEqual({ ts_code: "600519.SH", stock_name: "贵州茅台", source: "MANUAL" });
    expect(invalidations.mock.calls.map(([arg]) => arg?.queryKey)).toEqual(expect.arrayContaining([["watchlist"], ["action-queue"]]));
    expect(result.current.isFollowed).toBe(false);
  });

  it("同 tick 重复关注只发一次 POST，两调用复用同一 promise", async () => {
    const pending = deferred<Response>();
    const fetchMock = vi.fn((_input: RequestInfo | URL, init?: RequestInit) => init?.method === "POST" ? pending.promise : Promise.resolve(response([])));
    vi.stubGlobal("fetch", fetchMock);
    const client = makeClient();
    const { result } = renderHook(() => useSymbolFollow("600519.SH"), { wrapper: wrapperFor(client) });

    let first!: Promise<void>;
    let second!: Promise<void>;
    act(() => {
      first = result.current.follow();
      second = result.current.follow();
    });
    expect(first).toBe(second);
    await waitFor(() => expect(fetchMock.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(1));

    pending.resolve(response({ ts_code: "600519.SH" }));
    await act(async () => first);
  });

  it.each([
    { action: "follow" as const, method: "POST", rows: [] },
    { action: "unfollow" as const, method: "DELETE", rows: [{ id: 1, ts_code: "600519.SH", stage: "VERIFIED" }] },
  ])("$action 等两族并行重取完成后才结算、解锁并成功提示", async ({ action, method, rows }) => {
    const writes: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      writes.push(init?.method ?? "GET");
      return response({});
    }));
    const client = makeClient(rows);
    client.setQueryData(["action-queue", "active"], []);
    const { result } = renderHook(() => useSymbolFollow("600519.SH"), { wrapper: wrapperFor(client) });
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

    let first!: Promise<void>;
    let second!: Promise<void>;
    let settled = false;
    act(() => {
      first = result.current[action]();
      void first.then(() => { settled = true; });
    });
    await waitFor(() => expect(writes.filter((value) => value === method)).toHaveLength(1));
    await waitFor(() => {
      expect(watchFetch).toHaveBeenCalledTimes(1);
      expect(actionFetch).toHaveBeenCalledTimes(1);
    });
    expect(result.current.isPending).toBe(true);
    expect(settled).toBe(false);
    expect(toast.success).not.toHaveBeenCalled();

    act(() => { second = result.current[action](); });
    expect(second).toBe(first);
    expect(writes.filter((value) => value === method)).toHaveLength(1);
    act(() => watchRefetch.resolve([]));
    await act(async () => { await Promise.resolve(); });
    expect(settled).toBe(false);
    expect(result.current.isPending).toBe(true);
    expect(toast.success).not.toHaveBeenCalled();

    actionRefetch.resolve([]);
    await act(async () => first);
    await waitFor(() => expect(result.current.isPending).toBe(false));
    expect(settled).toBe(true);
    expect(toast.success).toHaveBeenCalledTimes(1);
    releaseWatchObserver();
    releaseActionObserver();
  });

  it("已关注直接取消只发一 DELETE，并按固定顺序刷新两族", async () => {
    const requests = createRequestLedger();
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      requests.record(input, init);
      return response({});
    }));
    const client = makeClient([{ id: 1, ts_code: "600519.SH", stage: "VERIFIED" }]);
    const invalidations = vi.spyOn(client, "invalidateQueries");
    const { result } = renderHook(() => useSymbolFollow("600519.SH"), { wrapper: wrapperFor(client) });
    await act(async () => result.current.unfollow());
    expect(requests.entries.filter(({ method }) => method === "DELETE")).toHaveLength(1);
    expect(invalidations.mock.calls.map(([filters]) => filters)).toEqual([
      { queryKey: ["watchlist"] }, { queryKey: ["action-queue"] },
    ]);
  });

  it("写失败零失效并释放单飞，人工重试只新增一笔原写请求", async () => {
    let attempt = 0;
    vi.stubGlobal("fetch", vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      if ((init?.method ?? "GET") === "GET") return response([]);
      attempt += 1;
      return attempt === 1
        ? new Response(JSON.stringify({ detail: "temporary" }), { status: 500, headers: { "Content-Type": "application/json" } })
        : response({});
    }));
    const client = makeClient();
    const invalidations = vi.spyOn(client, "invalidateQueries");
    const { result } = renderHook(() => useSymbolFollow("600519.SH"), { wrapper: wrapperFor(client) });
    await act(async () => { await expect(result.current.follow()).rejects.toThrow(); });
    expect(invalidations).not.toHaveBeenCalled();
    await act(async () => result.current.follow());
    expect(attempt).toBe(2);
    expect(invalidations.mock.calls.map(([filters]) => filters)).toEqual([
      { queryKey: ["watchlist"] }, { queryKey: ["action-queue"] },
    ]);
  });

  it("已关注先弹确认，确认后才 DELETE；失败不翻转服务端成员态", async () => {
    const rows = [{ id: 1, ts_code: "600519.SH", stock_name: "贵州茅台", stage: "VERIFIED" }];
    const requests = createRequestLedger();
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      requests.record(input, init);
      return new Response(JSON.stringify({ detail: "write failed" }), { status: 500, headers: { "Content-Type": "application/json" } });
    }));
    const client = makeClient(rows);
    const invalidations = vi.spyOn(client, "invalidateQueries");
    render(<SymbolFollowButton tsCode="600519.SH" stockName="贵州茅台" />, { wrapper: wrapperFor(client) });

    fireEvent.click(screen.getByRole("button", { name: "已关注" }));
    expect(screen.getByText(/同时移出自选盯盘与当前生命周期/)).toBeInTheDocument();
    expect(requests.entries.filter((call) => call.method === "DELETE")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "确认取消" }));

    await waitFor(() => expect(requests.entries.filter((call) => call.method === "DELETE")).toHaveLength(1));
    expect(requests.entries.find((call) => call.method === "DELETE")!.url).toContain("/watchlist/600519.SH");
    await waitFor(() => expect(screen.getByRole("button", { name: "已关注", hidden: true })).toBeInTheDocument());
    expect(client.getQueryData(["watchlist", null])).toEqual(rows);
    expect(invalidations).not.toHaveBeenCalled();
  });
});
