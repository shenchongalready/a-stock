import { describe, it, expect, vi, afterEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { useShadowAnalysisFlow } from "./decision";
import { asyncTaskConflictFixture } from "../msw/async-task-fixtures";
import { api } from "../client";

const UPLOAD = { file_content_base64: "Y29kZSxzaWRlCg==", file_name: "trades.csv" };

/** MSW-MIRROR-R2 ③:shadow 异步 task 流(POST→task.id→轮询 /tasks/{id}→result.shadow_account_id)。 */
function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

describe("useShadowAnalysisFlow · 异步 task 流", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("派发 → 轮询 running → succeeded → shadowId=result.shadow_account_id", async () => {
    let polls = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const u = String(input instanceof Request ? input.url : input);
        let body: unknown;
        if (u.includes("/shadow-account/analyze")) {
          body = { task: { id: 5001, status: "queued" }, dispatch: null };
        } else if (u.includes("/tasks/5001")) {
          polls += 1;
          body = polls <= 1 ? { id: 5001, status: "running", result: null } : { id: 5001, status: "succeeded", result: { shadow_account_id: 5 } };
        } else {
          body = {};
        }
        return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      }),
    );
    const { result } = renderHook(() => useShadowAnalysisFlow(30), { wrapper });
    result.current.start(UPLOAD);
    // 30ms poll 快于 waitFor 采样间隔,running 瞬态不稳定断言——以终态为准(两拍 stub 已证轮询发生:polls≥2)。
    await waitFor(() => expect(result.current.shadowId).toBe(5), { timeout: 3000 });
    expect(result.current.running).toBe(false);
    expect(result.current.failed).toBe(false);
    expect(polls).toBeGreaterThanOrEqual(2);
  });

  it("task failed → failed=true + errorSummary,不产 shadowId", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const u = String(input instanceof Request ? input.url : input);
        const body = u.includes("/shadow-account/analyze")
          ? { task: { id: 5002 }, dispatch: null }
          : { id: 5002, status: "failed", error_summary: "no trade rows", result: null };
        return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      }),
    );
    const { result } = renderHook(() => useShadowAnalysisFlow(30), { wrapper });
    result.current.start(UPLOAD);
    await waitFor(() => expect(result.current.failed).toBe(true), { timeout: 3000 });
    expect(result.current.shadowId).toBeNull();
    expect(result.current.errorSummary).toBe("任务执行失败，请重试");
  });

  it("异参 409 提取 existing task 后续轮询，POST 不重发", async () => {
    let posts = 0;
    let polls = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input instanceof Request ? input.url : input);
        if (url.includes("/shadow-account/analyze") && init?.method === "POST") {
          posts += 1;
          return new Response(JSON.stringify(asyncTaskConflictFixture), { status: 409, headers: { "Content-Type": "application/json" } });
        }
        if (url.includes("/tasks/5101")) {
          polls += 1;
          const body = polls === 1
            ? { id: 5101, status: "running", result: null }
            : { id: 5101, status: "succeeded", result: { shadow_account_id: 5 } };
          return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
        }
        return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
      }),
    );
    const { result } = renderHook(() => useShadowAnalysisFlow(30), { wrapper });
    result.current.start(UPLOAD);
    await waitFor(() => expect(result.current.shadowId).toBe(5), { timeout: 3000 });
    expect(result.current.conflict?.taskId).toBe("5101");
    expect(result.current.failed).toBe(false);
    expect(posts).toBe(1);
    expect(polls).toBeGreaterThanOrEqual(2);
  });

  it("45 次仍 running 后转超时并解锁，重试续查同一 task 不重发 POST", async () => {
    let posts = 0;
    let polls = 0;
    let complete = false;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input instanceof Request ? input.url : input);
        if (url.includes("/shadow-account/analyze") && init?.method === "POST") {
          posts += 1;
          return new Response(JSON.stringify({ task: { id: 5201 }, dispatch: null }), { status: 200, headers: { "Content-Type": "application/json" } });
        }
        if (url.includes("/tasks/5201")) {
          polls += 1;
          const body = complete
            ? { id: 5201, status: "succeeded", result: { shadow_account_id: 5 } }
            : { id: 5201, status: "running", result: null };
          return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
        }
        return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
      }),
    );
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const localWrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useShadowAnalysisFlow(60_000), { wrapper: localWrapper });
    act(() => {
      void result.current.start(UPLOAD);
    });

    const taskPrefix = ["async-task", "shadow-account-analysis"];
    const taskState = () => queryClient.getQueryCache()
      .findAll({ queryKey: taskPrefix, exact: false })
      .find((query) => query.queryKey[2] != null)?.state;
    await waitFor(() => expect(taskState()?.dataUpdateCount).toBe(1));
    for (let attempt = 0; attempt < 60 && (taskState()?.dataUpdateCount ?? 0) < 45; attempt += 1) {
      await act(async () => {
        await queryClient.refetchQueries({ queryKey: taskPrefix, exact: false });
      });
    }
    expect(taskState()?.dataUpdateCount).toBeGreaterThanOrEqual(45);
    await waitFor(() => expect(result.current.timedOut).toBe(true));
    expect(result.current.running).toBe(false);
    expect(result.current.failed).toBe(true);
    expect(result.current.errorSummary).toBe("分析超时");
    complete = true;

    act(() => {
      void result.current.continueTask();
    });
    await waitFor(() => expect(result.current.shadowId).toBe(5), { timeout: 3000 });
    expect(result.current.running).toBe(false);
    expect(result.current.failed).toBe(false);
    expect(posts).toBe(1);
    expect(polls).toBeGreaterThan(45);
    queryClient.clear();
  });

  it("上传请求传 file/base64 与 120s timeout opts", async () => {
    const post = vi.spyOn(api, "post").mockResolvedValue({ task: { id: 5301 }, dispatch: null });
    vi.stubGlobal("fetch", vi.fn(async () =>
      new Response(JSON.stringify({ id: 5301, status: "failed", error_summary: "stop" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    ));
    const { result } = renderHook(() => useShadowAnalysisFlow(30), { wrapper });

    act(() => {
      void result.current.start(UPLOAD);
    });

    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect(post).toHaveBeenCalledWith(
      "/shadow-account/analyze",
      UPLOAD,
      undefined,
      { timeoutMs: 120_000 },
    );
    vi.restoreAllMocks();
  });

  it("超时后上传新文件会创建新 POST，不会被静默改成续查旧任务", async () => {
    let posts = 0;
    const postedBodies: unknown[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input instanceof Request ? input.url : input);
        if (url.includes("/shadow-account/analyze") && init?.method === "POST") {
          posts += 1;
          postedBodies.push(JSON.parse(String(init.body)));
          return new Response(JSON.stringify({ task: { id: posts === 1 ? 5401 : 5402 }, dispatch: null }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        const taskId = url.includes("5402") ? 5402 : 5401;
        const body = taskId === 5402
          ? { id: 5402, status: "failed", error_summary: "new upload reached task" }
          : { id: 5401, status: "running" };
        return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      }),
    );
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const localWrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useShadowAnalysisFlow(60_000), { wrapper: localWrapper });
    act(() => {
      void result.current.start(UPLOAD);
    });
    const taskPrefix = ["async-task", "shadow-account-analysis"];
    const firstTaskQuery = () => queryClient.getQueryCache()
      .findAll({ queryKey: taskPrefix, exact: false })
      .find((query) => String(query.queryKey[2]) === "5401");
    const firstTaskState = () => firstTaskQuery()?.state;
    await waitFor(() => expect(firstTaskState()?.dataUpdateCount).toBe(1));
    for (let attempt = 0; attempt < 60 && (firstTaskState()?.dataUpdateCount ?? 0) < 45; attempt += 1) {
      await act(async () => {
        await queryClient.refetchQueries({ queryKey: firstTaskQuery()?.queryKey, exact: true });
      });
    }
    await waitFor(() => expect(result.current.timedOut).toBe(true));

    const replacement = { file_content_base64: "bmV3", file_name: "new.xlsx" };
    act(() => {
      void result.current.start(replacement);
    });
    await waitFor(() => expect(posts).toBe(2));
    expect(postedBodies).toEqual([UPLOAD, replacement]);
    await waitFor(() => expect(result.current.errorSummary).toBe("任务执行失败，请重试"));
    queryClient.clear();
  });
});
