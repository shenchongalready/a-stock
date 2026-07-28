import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { asyncTaskConflictFixture } from "../msw/async-task-fixtures";
import { benchTaskResultFixture } from "../msw/lab-fixtures";
import { useFactorIcSeries } from "./quant";

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((resolvePromise) => {
    resolve = resolvePromise;
  });
  return { promise, resolve };
}

describe("useFactorIcSeries · K-8 409 continuation", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("bench 409 接续 existing task，渲结果且不重发 POST", async () => {
    let posts = 0;
    let taskGets = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      if (url.includes("/quant/factors/bench") && init?.method === "POST") {
        posts += 1;
        return new Response(JSON.stringify(asyncTaskConflictFixture), { status: 409, headers: { "Content-Type": "application/json" } });
      }
      if (url.includes("/tasks/5101")) {
        taskGets += 1;
        return new Response(JSON.stringify(benchTaskResultFixture), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
    }));

    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const sharedWrapper = ({ children }: { children: ReactNode }) =>
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
    const first = renderHook(() => useFactorIcSeries("mom_20", true), { wrapper: sharedWrapper });
    await waitFor(() => expect(first.result.current.data?.available).toBe(true));
    expect(first.result.current.conflict?.taskId).toBe("5101");
    expect(first.result.current.isError).toBe(false);
    first.unmount();

    // 同 query cache 重挂载仍接既有 task，不因 409 error state 自动再 POST。
    const second = renderHook(() => useFactorIcSeries("mom_20", true), { wrapper: sharedWrapper });
    await waitFor(() => expect(second.result.current.data?.available).toBe(true));
    expect(posts).toBe(1);
    expect(taskGets).toBeGreaterThanOrEqual(1);
  });

  it("bench 同 tick 两次 refetch 共用 in-flight，网络面仅一次 POST", async () => {
    const pendingPost = deferred<Response>();
    let posts = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      if (url.includes("/quant/factors/bench") && init?.method === "POST") {
        posts += 1;
        return pendingPost.promise;
      }
      if (url.includes("/tasks/")) {
        return new Response(JSON.stringify(benchTaskResultFixture), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
    }));

    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const dispatchKey = ["quant", "factor-bench-dispatch", "mom_20"];
    queryClient.setQueryData(dispatchKey, {
      response: { task: { id: 5101 }, dispatch: null },
      conflict: null,
    });
    const wrapper = ({ children }: { children: ReactNode }) =>
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
    const { result } = renderHook(() => useFactorIcSeries("mom_20", false), { wrapper });

    act(() => {
      result.current.refetch();
      result.current.refetch();
    });
    await waitFor(() => expect(posts).toBe(1));

    await act(async () => {
      pendingPost.resolve(new Response(
        JSON.stringify({ task: { id: 5102 }, dispatch: null }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ));
    });
    await waitFor(() => {
      const cached = queryClient.getQueryData<{ response?: { task?: { id?: number } } }>(dispatchKey);
      expect(cached?.response?.task?.id).toBe(5102);
    });
    expect(posts).toBe(1);
  });
});
