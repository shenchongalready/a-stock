import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { asyncTaskConflictFixture, stockAnalysisDispatchFixture, stockAnalysisTaskDoneFixture } from "../msw/async-task-fixtures";
import { useAnalyzeStock, useStockReports } from "./symbol";

function wrapper({ children }: { children: ReactNode }) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
}

describe("useAnalyzeStock · K-8 single-flight", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("stock-analysis 409 映射为占用态并续轮询，不发第二次 POST", async () => {
    let posts = 0;
    let taskGets = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      if (url.includes("/stocks/600519.SH/analyze/async") && init?.method === "POST") {
        posts += 1;
        return new Response(JSON.stringify(asyncTaskConflictFixture), { status: 409, headers: { "Content-Type": "application/json" } });
      }
      if (url.includes("/tasks/5101")) {
        taskGets += 1;
        return new Response(JSON.stringify(stockAnalysisTaskDoneFixture), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
    }));

    const { result } = renderHook(() => useAnalyzeStock("600519.SH"), { wrapper });
    act(() => {
      void result.current.mutate();
    });
    await waitFor(() => expect(result.current.done).toBe(true));
    expect(result.current.conflict?.taskId).toBe("5101");
    expect(result.current.isError).toBe(false);
    expect(posts).toBe(1);
    expect(taskGets).toBeGreaterThanOrEqual(1);
  });

  it("accepted 与 done 都刷新个股研报、自选生命周期和动作队列", async () => {
    let resolveTask!: (response: Response) => void;
    const taskResponse = new Promise<Response>((resolve) => {
      resolveTask = resolve;
    });
    vi.stubGlobal("fetch", vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method !== "POST") return taskResponse;
      return new Response(JSON.stringify(stockAnalysisDispatchFixture), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }));
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    const invalidate = vi.spyOn(queryClient, "invalidateQueries");
    const lifecycleWrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useAnalyzeStock("600519.SH"), { wrapper: lifecycleWrapper });
    act(() => {
      void result.current.mutate();
    });
    await waitFor(() => expect(result.current.taskId).toBe("5101"));
    expect(invalidate).toHaveBeenCalledTimes(3);
    expect(invalidate.mock.calls.map((call) => call[0]?.queryKey)).toEqual([
      ["reports", "stock", "600519.SH"],
      ["watchlist"],
      ["action-queue"],
    ]);

    act(() => resolveTask(new Response(JSON.stringify(stockAnalysisTaskDoneFixture), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    })));
    await waitFor(() => expect(result.current.done).toBe(true));
    await waitFor(() => expect(invalidate).toHaveBeenCalledTimes(6));

    const keys = invalidate.mock.calls.map((call) => call[0]?.queryKey);
    expect(keys.filter((key) => JSON.stringify(key) === JSON.stringify(["reports", "stock", "600519.SH"]))).toHaveLength(2);
    expect(keys.filter((key) => JSON.stringify(key) === JSON.stringify(["watchlist"]))).toHaveLength(2);
    expect(keys.filter((key) => JSON.stringify(key) === JSON.stringify(["action-queue"]))).toHaveLength(2);
  });

  it("服务端明确 failed 暴露规范化 status 与固定公开摘要，并立即解锁重试", async () => {
    vi.stubGlobal("fetch", vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST") {
        return new Response(JSON.stringify(stockAnalysisDispatchFixture), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(JSON.stringify({
        ...stockAnalysisTaskDoneFixture,
        status: "FAILED",
        error_summary: "风险模型数据不足",
        result: null,
      }), { status: 200, headers: { "Content-Type": "application/json" } });
    }));

    const { result } = renderHook(() => useAnalyzeStock("600519.SH"), { wrapper });
    act(() => {
      void result.current.mutate();
    });
    await waitFor(() => expect(result.current.failed).toBe(true));
    expect(result.current.taskStatus).toBe("failed");
    expect(result.current.failureMessage).toBe("任务执行失败，请重试");
    expect(result.current.isPending).toBe(false);
  });

  it("A dispatch 迟到 accepted 只按 origin 标 A stale，不失效 B 报告或启动 A task", async () => {
    let taskGets = 0;
    let resolveDispatch!: (response: Response) => void;
    const pendingDispatch = new Promise<Response>((resolve) => {
      resolveDispatch = resolve;
    });
    vi.stubGlobal("fetch", vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST") return pendingDispatch;
      if (String(_input instanceof Request ? _input.url : _input).includes("/tasks/")) taskGets += 1;
      throw new Error("迟到 A 不应启动 task GET");
    }));
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    const invalidate = vi.spyOn(queryClient, "invalidateQueries");
    const lifecycleWrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
    const flow = renderHook(({ code }: { code: string }) => useAnalyzeStock(code), {
      wrapper: lifecycleWrapper,
      initialProps: { code: "600519.SH" },
    });

    let request: ReturnType<typeof flow.result.current.mutate>;
    act(() => {
      request = flow.result.current.mutate();
    });
    await waitFor(() => expect(flow.result.current.running).toBe(true));
    flow.rerender({ code: "000001.SZ" });
    await waitFor(() => expect(flow.result.current.running).toBe(false));
    await act(async () => {
      resolveDispatch(new Response(JSON.stringify(stockAnalysisDispatchFixture), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }));
      await request;
    });

    const keys = invalidate.mock.calls.map((call) => call[0]?.queryKey);
    expect(keys.filter((key) => JSON.stringify(key) === JSON.stringify(["reports", "stock", "600519.SH"]))).toHaveLength(1);
    expect(keys.filter((key) => JSON.stringify(key) === JSON.stringify(["reports", "stock", "000001.SZ"]))).toHaveLength(0);
    expect(keys.filter((key) => JSON.stringify(key) === JSON.stringify(["watchlist"]))).toHaveLength(1);
    expect(keys.filter((key) => JSON.stringify(key) === JSON.stringify(["action-queue"]))).toHaveLength(1);
    expect(taskGets).toBe(0);
    expect(flow.result.current.taskId).toBeNull();
    expect(flow.result.current.running).toBe(false);
    expect(flow.result.current.failed).toBe(false);
  });

  it("A running 切 B 会取消旧 observer；B 不继承状态/失效，返回 A 后由 reports GET 刷新", async () => {
    let posts = 0;
    let taskGets = 0;
    let taskAborts = 0;
    let genericTaskGets = 0;
    const reportGets = new Map<string, number>();
    const taskUrls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      if (url.includes("/reports?")) {
        const code = new URL(url).searchParams.get("ts_code") ?? "missing";
        reportGets.set(code, (reportGets.get(code) ?? 0) + 1);
        return new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } });
      }
      if (url.includes("/stocks/600519.SH/analyze/async") && init?.method === "POST") {
        posts += 1;
        if (posts === 1) {
          return new Response(JSON.stringify(stockAnalysisDispatchFixture), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        return new Response(JSON.stringify(asyncTaskConflictFixture), {
          status: 409,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.includes("/tasks/5101")) {
        taskGets += 1;
        taskUrls.push(url);
        if (taskGets > 1) {
          return new Response(JSON.stringify(stockAnalysisTaskDoneFixture), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        return await new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => {
            taskAborts += 1;
            reject(new DOMException("aborted", "AbortError"));
          }, { once: true });
        });
      }
      if (/\/tasks(?:\?|$)/.test(url)) genericTaskGets += 1;
      return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
    }));

    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    const invalidate = vi.spyOn(queryClient, "invalidateQueries");
    const lifecycleWrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
    const flow = renderHook(
      ({ code }: { code: string }) => ({ reports: useStockReports(code), analyze: useAnalyzeStock(code) }),
      { wrapper: lifecycleWrapper, initialProps: { code: "600519.SH" } },
    );
    await waitFor(() => expect(reportGets.get("600519.SH")).toBe(1));

    act(() => {
      void flow.result.current.analyze.mutate();
    });
    await waitFor(() => expect(taskGets).toBe(1));
    expect(flow.result.current.analyze.running).toBe(true);
    expect(reportGets.get("600519.SH")).toBe(1);

    flow.rerender({ code: "000001.SZ" });
    await waitFor(() => expect(taskAborts).toBe(1));
    await waitFor(() => expect(reportGets.get("000001.SZ")).toBe(1));
    expect(flow.result.current.analyze.running).toBe(false);
    expect(flow.result.current.analyze.taskId).toBeNull();
    expect(flow.result.current.analyze.conflict).toBeNull();
    expect(invalidate.mock.calls.some((call) =>
      JSON.stringify(call[0]?.queryKey) === JSON.stringify(["reports", "stock", "000001.SZ"]),
    )).toBe(false);

    flow.rerender({ code: "600519.SH" });
    await waitFor(() => expect(reportGets.get("600519.SH")).toBe(2));
    expect(taskGets).toBe(1);

    act(() => {
      void flow.result.current.analyze.mutate();
      void flow.result.current.analyze.mutate();
    });
    await waitFor(() => expect(flow.result.current.analyze.done).toBe(true));
    await waitFor(() => expect(reportGets.get("600519.SH")).toBe(3));
    expect(posts).toBe(2);
    expect(taskGets).toBe(2);
    expect(taskUrls.every((url) => url.includes("/tasks/5101"))).toBe(true);
    expect(genericTaskGets).toBe(0);
    expect(reportGets.get("000001.SZ")).toBe(1);
  });
});
