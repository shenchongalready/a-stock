import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  backtestDispatchFixture,
  backtestRunsListFixture,
  backtestTaskDoneFixture,
  backtestTaskRunningFixture,
} from "../msw/lab-fixtures";
import { useBacktestRuns, useCreateBacktest } from "./quant";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

const input = { strategy: "ma_cross_long_only" as const, ts_codes: ["600519.SH"] };
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

type Counters = { posts: number; historyGets: number; taskUrls: string[] };
type SetupOptions = {
  task: (poll: number) => Response | Promise<Response>;
  dispatch?: () => Response | Promise<Response>;
  pollMs?: number;
};

async function setup({ task, dispatch = () => json(backtestDispatchFixture), pollMs = 1 }: SetupOptions) {
  const counters: Counters = { posts: 0, historyGets: 0, taskUrls: [] };
  const fetchMock = vi.fn(async (request: RequestInfo | URL, init?: RequestInit) => {
    const url = String(request instanceof Request ? request.url : request);
    const pathname = new URL(url, "http://localhost").pathname;
    const method = init?.method ?? (request instanceof Request ? request.method : "GET");
    if (method === "POST" && pathname.endsWith("/quant/backtest/runs")) {
      counters.posts += 1;
      return dispatch();
    }
    if (method === "GET" && pathname.endsWith("/quant/backtest/runs")) {
      counters.historyGets += 1;
      return json(backtestRunsListFixture);
    }
    if (method === "GET" && pathname.includes("/tasks/")) {
      counters.taskUrls.push(url);
      return task(counters.taskUrls.length);
    }
    throw new Error(`unexpected request: ${method} ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;

  const history = renderHook(() => useBacktestRuns({ status: "completed", limit: 20 }), { wrapper });
  await waitFor(() => expect(history.result.current.isSuccess).toBe(true));
  expect(counters.historyGets).toBe(1);
  history.unmount();

  const flow = renderHook(() => useCreateBacktest(pollMs), { wrapper });
  return { ...flow, counters, fetchMock };
}

function expectOnlyExactTaskGets(urls: string[], taskId = "6201") {
  expect(urls.length).toBeGreaterThan(0);
  expect(urls.every((url) => new URL(url, "http://localhost").pathname.endsWith(`/tasks/${taskId}`))).toBe(true);
}

describe("useCreateBacktest · 完成后 inactive 历史真重取", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("running 只轮询精确 task，历史 GET 保持初始一次", async () => {
    const { result, counters, unmount } = await setup({ task: () => json(backtestTaskRunningFixture), pollMs: 1000 });
    act(() => { result.current.mutate(input); });
    await waitFor(() => expect(counters.taskUrls).toHaveLength(1));
    expect(counters).toMatchObject({ posts: 1, historyGets: 1 });
    expectOnlyExactTaskGets(counters.taskUrls);
    unmount();
  });

  it("首次 succeeded 让已卸载历史实际 GET 1→2，同 task rerender 不产生第三次", async () => {
    const flow = await setup({ task: () => json(backtestTaskDoneFixture) });
    act(() => { flow.result.current.mutate(input); });
    await waitFor(() => expect(flow.result.current.done).toBe(true));
    await waitFor(() => expect(flow.counters.historyGets).toBe(2));
    expect(flow.counters.posts).toBe(1);
    expectOnlyExactTaskGets(flow.counters.taskUrls);
    flow.rerender();
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(flow.counters.historyGets).toBe(2);
  });

  it.each(["failed", "cancelled"])("%s 终态不重取历史、不伪造成功", async (status) => {
    const flow = await setup({ task: () => json({ ...backtestTaskDoneFixture, status, error_summary: status }) });
    act(() => { flow.result.current.mutate(input); });
    await waitFor(() => expect(flow.result.current.failed).toBe(true));
    expect(flow.result.current.done).toBe(false);
    expect(flow.counters).toMatchObject({ posts: 1, historyGets: 1 });
    expectOnlyExactTaskGets(flow.counters.taskUrls);
  });

  it("45 拍 running 超时不重取历史", async () => {
    const flow = await setup({ task: () => json(backtestTaskRunningFixture) });
    act(() => { flow.result.current.mutate(input); });
    await waitFor(() => expect(flow.result.current.failed).toBe(true), { timeout: 5000 });
    expect(flow.result.current.errorSummary).toBe("任务等待超时");
    expect(flow.counters.historyGets).toBe(1);
    expectOnlyExactTaskGets(flow.counters.taskUrls);
  });

  it("409 接续 existing_task_id 完成后同样只新增一次历史 GET", async () => {
    const flow = await setup({
      dispatch: () => json({ detail: "task already running with different parameters: quant.backtest_run existing_task_id=6201" }, 409),
      task: () => json(backtestTaskDoneFixture),
    });
    act(() => { flow.result.current.mutate(input); });
    await waitFor(() => expect(flow.result.current.done).toBe(true));
    await waitFor(() => expect(flow.counters.historyGets).toBe(2));
    expect(flow.counters.posts).toBe(1);
    expectOnlyExactTaskGets(flow.counters.taskUrls);
    flow.rerender();
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(flow.counters.historyGets).toBe(2);
  });
});
