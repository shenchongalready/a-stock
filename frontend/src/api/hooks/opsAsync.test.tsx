import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { asyncTaskConflictFixture } from "../msw/async-task-fixtures";
import {
  coverageRefreshDispatchFixture,
  coverageRefreshTaskDoneFixture,
  coverageRefreshTaskRunningFixture,
} from "../msw/ops-fixtures";
import { useRefreshCoverageSnapshot } from "./opsAsync";

function response(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function harness() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  return { client, wrapper };
}

describe("useRefreshCoverageSnapshot · 公共异步任务生命周期", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("第 45 次同形 running 落稳后超时、停止并解锁；显式重试才新增一次 POST", async () => {
    let posts = 0;
    let taskGets = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      if (url.includes("/coverage-snapshot/async") && init?.method === "POST") {
        posts += 1;
        return response(coverageRefreshDispatchFixture);
      }
      if (url.includes("/tasks/5050")) {
        taskGets += 1;
        return response(posts >= 2 ? coverageRefreshTaskDoneFixture : coverageRefreshTaskRunningFixture);
      }
      throw new Error(`unexpected request: ${url}`);
    }));
    const { wrapper } = harness();
    const { result } = renderHook(() => useRefreshCoverageSnapshot(1), { wrapper });

    act(() => result.current.start());
    await waitFor(() => expect(result.current.errorSummary).toBe("刷新任务等待超时"), { timeout: 8000 });
    expect(result.current.failed).toBe(true);
    expect(result.current.running).toBe(false);
    expect(posts).toBe(1);
    expect(taskGets).toBe(45);

    act(() => result.current.start());
    await waitFor(() => expect(posts).toBe(2));
    await waitFor(() => expect(result.current.running).toBe(false));
    expect(taskGets).toBe(46);
  });

  it("paused 即使已有 45 次数据也不误判超时", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input instanceof Request ? input.url : input);
      return response(url.includes("/tasks/5050") ? coverageRefreshTaskRunningFixture : coverageRefreshDispatchFixture);
    }));
    const { client, wrapper } = harness();
    const { result } = renderHook(() => useRefreshCoverageSnapshot(60_000), { wrapper });

    act(() => result.current.start());
    await waitFor(() => expect(result.current.running).toBe(true));
    await waitFor(() => expect(client.getQueryData(["async-task", "ops-coverage-snapshot-refresh", "5050"])).toBeDefined());
    const taskQuery = client.getQueryCache().find({
      queryKey: ["async-task", "ops-coverage-snapshot-refresh", "5050"],
      exact: true,
    });
    act(() => taskQuery?.setState({ fetchStatus: "paused", dataUpdateCount: 45 }));

    expect(result.current.failed).toBe(false);
    expect(result.current.running).toBe(true);
    expect(result.current.errorSummary).toBeNull();
  });

  it("409 只接续既有任务；成功后精确失效 data-sync", async () => {
    let posts = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      if (url.includes("/coverage-snapshot/async") && init?.method === "POST") {
        posts += 1;
        return response(asyncTaskConflictFixture, 409);
      }
      if (url.includes("/tasks/5101")) return response(coverageRefreshTaskDoneFixture);
      throw new Error(`unexpected request: ${url}`);
    }));
    const { client, wrapper } = harness();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const { result } = renderHook(() => useRefreshCoverageSnapshot(1), { wrapper });

    act(() => result.current.start());
    await waitFor(() => expect(result.current.conflict?.taskId).toBe("5101"));
    await waitFor(() => expect(result.current.running).toBe(false));

    expect(result.current.failed).toBe(false);
    expect(posts).toBe(1);
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["ops", "data-sync"] });
  });
});
