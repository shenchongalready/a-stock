import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider, QueryObserver } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createRequestLedger, deferred } from "@/test/asyncScenario";
import {
  eventReportDispatchFixture,
  eventReportTaskResultFixture,
  premarketDispatchFixture,
  premarketTaskResultFixture,
} from "../msw/lab-fixtures";
import { stockAnalysisDispatchFixture, stockAnalysisTaskDoneFixture } from "../msw/async-task-fixtures";
import { useStartEventReport, useStartPremarketBrief, useStartResearchTask } from "./research";

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

const response = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });

function harness() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const hookWrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  return { client, hookWrapper };
}

describe("research report dispatch · POST→task poll", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("盘前简报命中真实 async endpoint 并轮询 task.id", async () => {
    const requests = createRequestLedger();
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const request = requests.record(input, init);
      return response(request.method === "POST" ? premarketDispatchFixture : premarketTaskResultFixture);
    }));
    const { result } = renderHook(() => useStartPremarketBrief(), { wrapper });
    act(() => { void result.current.mutate(); });
    await waitFor(() => expect(result.current.done).toBe(true));
    expect(requests.entries.filter((call) => call.method === "POST")).toEqual([
      expect.objectContaining({ url: expect.stringContaining("/reports/premarket/generate/async") }),
    ]);
    expect(requests.entries.some((call) => call.url.includes("/tasks/premarket-20260717"))).toBe(true);
  });

  it("事件研报 dispatch=null 仍以 task.id 续轮询且 POST 仅一次", async () => {
    const requests = createRequestLedger();
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const request = requests.record(input, init);
      if (request.method === "POST") return response(eventReportDispatchFixture);
      return response(eventReportTaskResultFixture);
    }));
    const { result } = renderHook(() => useStartEventReport(), { wrapper });
    act(() => { void result.current.mutate(); });
    await waitFor(() => expect(result.current.done).toBe(true));
    expect(requests.entries.filter(({ method }) => method === "POST")).toHaveLength(1);
    expect(requests.entries.some(({ url }) => url.includes("/workflows/event-driven-report/async"))).toBe(true);
    expect(requests.entries.some(({ url }) => url.includes("/tasks/event-report-20260717"))).toBe(true);
  });

  it("Lab 个股研判记录本次 ts_code：accepted 刷三族，done 再刷三族与该股研报", async () => {
    const urls: string[] = [];
    const taskResponse = deferred<Response>();
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      urls.push(url);
      return init?.method === "POST" ? response(stockAnalysisDispatchFixture) : taskResponse.promise;
    }));
    const { client, hookWrapper } = harness();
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
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const { result } = renderHook(() => useStartResearchTask(), { wrapper: hookWrapper });
    act(() => {
      void result.current.mutate({ task_type: "stock_analysis", ts_code: "000001.SZ" });
    });
    await waitFor(() => expect(result.current.taskId).toBe("5101"));
    expect(invalidate.mock.calls.map((call) => call[0]?.queryKey)).toEqual([
      ["tasks"],
      ["watchlist"],
      ["action-queue"],
    ]);
    expect(watchFetch).toHaveBeenCalledTimes(1);
    expect(actionFetch).toHaveBeenCalledTimes(1);
    watchRefetch.resolve([]);
    actionRefetch.resolve([]);

    act(() => taskResponse.resolve(response(stockAnalysisTaskDoneFixture)));
    await waitFor(() => expect(result.current.done).toBe(true));
    await waitFor(() => expect(invalidate).toHaveBeenCalledTimes(7));

    const keys = invalidate.mock.calls.map((call) => call[0]?.queryKey);
    expect(keys.filter((key) => JSON.stringify(key) === JSON.stringify(["tasks"]))).toHaveLength(2);
    expect(keys.filter((key) => JSON.stringify(key) === JSON.stringify(["watchlist"]))).toHaveLength(2);
    expect(keys.filter((key) => JSON.stringify(key) === JSON.stringify(["action-queue"]))).toHaveLength(2);
    expect(keys).toContainEqual(["reports", "stock", "000001.SZ"]);
    expect(urls.some((url) => url.includes("/stocks/000001.SZ/analyze/async"))).toBe(true);
    releaseWatchObserver();
    releaseActionObserver();
  });

  it("盘前任务 accepted 只刷 tasks；done 才刷报告列表与 premarket latest", async () => {
    const taskResponse = deferred<Response>();
    vi.stubGlobal("fetch", vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST") return response(premarketDispatchFixture);
      return taskResponse.promise;
    }));
    const { client, hookWrapper } = harness();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const listKey = ["reports", { limit: 5 }] as const;
    const stockKey = ["reports", "stock", "600519.SH"] as const;
    const latestKey = ["report", "premarket", "latest"] as const;
    client.setQueryData(listKey, []);
    client.setQueryData(stockKey, []);
    client.setQueryData(latestKey, { id: 1 });
    const { result } = renderHook(() => useStartPremarketBrief(), { wrapper: hookWrapper });
    act(() => {
      void result.current.mutate();
    });
    await waitFor(() => expect(result.current.taskId).toBe("premarket-20260717"));
    expect(invalidate.mock.calls.map((call) => call[0]?.queryKey)).toEqual([["tasks"]]);
    expect(client.getQueryState(listKey)?.isInvalidated).toBe(false);
    expect(client.getQueryState(latestKey)?.isInvalidated).toBe(false);

    act(() => taskResponse.resolve(response(premarketTaskResultFixture)));
    await waitFor(() => expect(result.current.done).toBe(true));
    await waitFor(() => expect(client.getQueryState(listKey)?.isInvalidated).toBe(true));
    expect(client.getQueryState(stockKey)?.isInvalidated).toBe(false);
    expect(client.getQueryState(latestKey)?.isInvalidated).toBe(true);
  });

  it("事件研报 done 刷报告列表，但绝不失效 premarket latest", async () => {
    vi.stubGlobal("fetch", vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) =>
      response(init?.method === "POST" ? eventReportDispatchFixture : eventReportTaskResultFixture),
    ));
    const { client, hookWrapper } = harness();
    const listKey = ["reports", { limit: 5 }] as const;
    const stockKey = ["reports", "stock", "600519.SH"] as const;
    const latestKey = ["report", "premarket", "latest"] as const;
    client.setQueryData(listKey, []);
    client.setQueryData(stockKey, []);
    client.setQueryData(latestKey, { id: 1 });
    const { result } = renderHook(() => useStartEventReport(), { wrapper: hookWrapper });
    act(() => {
      void result.current.mutate();
    });
    await waitFor(() => expect(result.current.done).toBe(true));
    await waitFor(() => expect(client.getQueryState(listKey)?.isInvalidated).toBe(true));
    expect(client.getQueryState(stockKey)?.isInvalidated).toBe(false);
    expect(client.getQueryState(latestKey)?.isInvalidated).toBe(false);
  });
});
