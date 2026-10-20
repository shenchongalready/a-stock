import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { toast } from "sonner";
import { ApiError, TimeoutError } from "../client";
import { asyncTaskConflictFixture, stockAnalysisDispatchFixture, stockAnalysisTaskDoneFixture } from "../msw/async-task-fixtures";
import type { AsyncTaskDispatch } from "../schemas/tasks";
import { useAsyncTaskMutation } from "./asyncTaskMutation";

function wrapper({ children }: { children: ReactNode }) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
}

function createWrapper() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return {
    queryClient,
    wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>,
  };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

function memoryStorage(): Storage {
  const values = new Map<string, string>();
  return {
    get length() { return values.size; },
    clear: () => values.clear(),
    getItem: (key) => values.get(key) ?? null,
    key: (index) => [...values.keys()][index] ?? null,
    removeItem: (key) => { values.delete(key); },
    setItem: (key, value) => { values.set(key, String(value)); },
  };
}

describe("useAsyncTaskMutation · single-flight continuation", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("409 只派发一次，提取 existing_task_id 后续轮询到终态", async () => {
    const raw = "RAW-409-/srv/app.py-token-secret";
    const dispatch = vi.fn().mockRejectedValue(new ApiError("HTTP 409", 409, `${asyncTaskConflictFixture.detail} ${raw}`));
    const taskGets: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      taskGets.push(String(input instanceof Request ? input.url : input));
      return new Response(JSON.stringify(stockAnalysisTaskDoneFixture), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    const harness = createWrapper();
    const { result } = renderHook(
      () => useAsyncTaskMutation<void>({ scope: "test-conflict", dispatch, acceptedMessage: "ok", errorMessage: "fail", pollMs: 10 }),
      { wrapper: harness.wrapper },
    );

    act(() => {
      void result.current.mutate();
    });
    await waitFor(() => expect(result.current.done).toBe(true));
    expect(result.current.conflict?.taskId).toBe("5101");
    expect(result.current.failed).toBe(false);
    expect(dispatch).toHaveBeenCalledTimes(1);
    expect(taskGets.some((url) => url.includes("/tasks/5101"))).toBe(true);
    const mutationError = harness.queryClient.getMutationCache().getAll()[0]?.state.error;
    expect(mutationError).toBeInstanceOf(ApiError);
    expect(String((mutationError as ApiError).detail)).not.toContain(raw);
  });

  it("同参复用 dispatch=null 直接用 task.id，绝不补发第二次 POST", async () => {
    const dispatch = vi.fn().mockResolvedValue(stockAnalysisDispatchFixture);
    vi.stubGlobal("fetch", vi.fn(async () =>
      new Response(JSON.stringify(stockAnalysisTaskDoneFixture), { status: 200, headers: { "Content-Type": "application/json" } }),
    ));
    const { result } = renderHook(
      () => useAsyncTaskMutation<void>({ scope: "test-reused", dispatch, acceptedMessage: "ok", errorMessage: "fail", pollMs: 10 }),
      { wrapper },
    );

    act(() => {
      void result.current.mutate();
    });
    await waitFor(() => expect(result.current.done).toBe(true));
    expect(result.current.taskId).toBe("5101");
    expect(dispatch).toHaveBeenCalledTimes(1);
  });

  it("同 tick 连调复用同一 promise：网络仅一次，两调用方拿同 task", async () => {
    const pending = deferred<unknown>();
    const dispatch = vi.fn(() => pending.promise);
    vi.stubGlobal("fetch", vi.fn(async () =>
      new Response(JSON.stringify(stockAnalysisTaskDoneFixture), { status: 200, headers: { "Content-Type": "application/json" } }),
    ));
    const { result } = renderHook(
      () => useAsyncTaskMutation<void>({ scope: "test-double-click", dispatch, acceptedMessage: "ok", errorMessage: "fail", pollMs: 10 }),
      { wrapper },
    );

    let first: Promise<AsyncTaskDispatch | undefined> | undefined;
    let second: Promise<AsyncTaskDispatch | undefined> | undefined;
    act(() => {
      first = result.current.mutate();
      second = result.current.mutate();
    });
    expect(second).toBe(first);
    await waitFor(() => expect(dispatch).toHaveBeenCalledTimes(1));

    let response: AsyncTaskDispatch | undefined;
    await act(async () => {
      pending.resolve(stockAnalysisDispatchFixture);
      response = await first;
    });
    expect(response?.task.id).toBe(5101);
    await waitFor(() => expect(result.current.done).toBe(true));
    expect(dispatch).toHaveBeenCalledTimes(1);
  });

  it("失败完成后释放 in-flight，允许用户再次派发", async () => {
    const firstAttempt = deferred<unknown>();
    const dispatch = vi.fn()
      .mockImplementationOnce(() => firstAttempt.promise)
      .mockResolvedValueOnce(stockAnalysisDispatchFixture);
    vi.stubGlobal("fetch", vi.fn(async () =>
      new Response(JSON.stringify(stockAnalysisTaskDoneFixture), { status: 200, headers: { "Content-Type": "application/json" } }),
    ));
    const { result } = renderHook(
      () => useAsyncTaskMutation<void>({ scope: "test-release", dispatch, acceptedMessage: "ok", errorMessage: "fail", pollMs: 10 }),
      { wrapper },
    );

    let failedAttempt: Promise<AsyncTaskDispatch | undefined> | undefined;
    act(() => {
      failedAttempt = result.current.mutate();
    });
    await act(async () => {
      firstAttempt.reject(new Error("dispatch failed"));
      await failedAttempt;
    });
    await waitFor(() => expect(result.current.failed).toBe(true));

    let retry: Promise<AsyncTaskDispatch | undefined> | undefined;
    act(() => {
      retry = result.current.mutate();
    });
    await act(async () => {
      await retry;
    });
    expect(dispatch).toHaveBeenCalledTimes(2);
    await waitFor(() => expect(result.current.done).toBe(true));
  });

  it("task failed 进入诚实失败态，但只暴露固定摘要", async () => {
    const dispatch = vi.fn().mockResolvedValue(stockAnalysisDispatchFixture);
    let taskGets = 0;
    vi.stubGlobal("fetch", vi.fn(async () => {
      taskGets += 1;
      return new Response(JSON.stringify({
        ...stockAnalysisTaskDoneFixture,
        status: "failed",
        error_summary: "traceback /srv/app.py DSN token secret",
        result: null,
      }), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    const { result } = renderHook(
      () => useAsyncTaskMutation<void>({ scope: "test-failed", dispatch, acceptedMessage: "ok", errorMessage: "fail", pollMs: 1 }),
      { wrapper },
    );

    act(() => {
      void result.current.mutate();
    });
    await waitFor(() => expect(result.current.failed).toBe(true));
    expect(result.current.running).toBe(false);
    expect(result.current.taskStatus).toBe("failed");
    expect(result.current.errorSummary).toBe("任务执行失败，请重试");
    expect(dispatch).toHaveBeenCalledTimes(1);
    expect(taskGets).toBe(1);
  });

  it.each([
    ["error", "任务执行失败，请重试"],
    ["cancelled", "任务已取消"],
    ["canceled", "任务已取消"],
  ])("task %s 别名进入对应固定终态", async (status, expected) => {
    const dispatch = vi.fn().mockResolvedValue(stockAnalysisDispatchFixture);
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({
      ...stockAnalysisTaskDoneFixture,
      status,
      error_summary: "RAW traceback token secret",
      result: { raw: "RAW traceback token secret" },
    }), { status: 200, headers: { "Content-Type": "application/json" } })));
    const { result } = renderHook(
      () => useAsyncTaskMutation<void>({ scope: `test-${status}`, dispatch, acceptedMessage: "ok", errorMessage: "fail", pollMs: 1 }),
      { wrapper },
    );
    act(() => { void result.current.mutate(); });
    await waitFor(() => expect(result.current.failed).toBe(true));
    expect(result.current.running).toBe(false);
    expect(result.current.errorSummary).toBe(expected);
  });

  it.each([
    ["network", () => Promise.reject(new Error("task network failed"))],
    ["schema", () => Promise.resolve(new Response(JSON.stringify({ id: 5101, status: false }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    }))],
  ])("task GET %s 错误不伪造服务端终态", async (_kind, response) => {
    const dispatch = vi.fn().mockResolvedValue(stockAnalysisDispatchFixture);
    vi.stubGlobal("fetch", vi.fn(response));
    const { result } = renderHook(
      () => useAsyncTaskMutation<void>({ scope: "test-read-error", dispatch, acceptedMessage: "ok", errorMessage: "fail", pollMs: 1 }),
      { wrapper },
    );

    act(() => {
      void result.current.mutate();
    });
    await waitFor(() => expect(result.current.failed).toBe(true));
    expect(result.current.taskStatus).toBeNull();
    expect(result.current.done).toBe(false);
    expect(result.current.errorSummary).toBe("任务状态读取失败，请重试");
  });

  it("连续 45 拍非终态后停止轮询并进入超时态", async () => {
    const dispatch = vi.fn().mockResolvedValue(stockAnalysisDispatchFixture);
    let taskGets = 0;
    vi.stubGlobal("fetch", vi.fn(async () => {
      taskGets += 1;
      return new Response(JSON.stringify({
        id: 5101,
        task_type: "report.stock_analysis",
        status: "running",
        error_summary: null,
        result: null,
      }), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    const { result } = renderHook(
      () => useAsyncTaskMutation<void>({ scope: "test-timeout", dispatch, acceptedMessage: "ok", errorMessage: "fail", pollMs: 1 }),
      { wrapper },
    );

    act(() => {
      void result.current.mutate();
    });
    await waitFor(() => expect(result.current.errorSummary).toBe("任务等待超时"), { timeout: 8000 });
    expect(result.current.failed).toBe(true);
    expect(result.current.running).toBe(false);
    expect(result.current.taskStatus).toBe("running");
    expect(dispatch).toHaveBeenCalledTimes(1);
    expect(taskGets).toBe(45);
  });

  it("非 409 ApiError.detail 只按 HTTP status 投影，不暴露字符串或对象原文", async () => {
    const dispatch = vi.fn()
      .mockRejectedValueOnce(new ApiError("HTTP 413", 413, "上传文件超过 20MB"))
      .mockRejectedValueOnce(new ApiError("HTTP 400", 400, { reason: "bad rows" }));
    const { result } = renderHook(
      () => useAsyncTaskMutation<void>({ scope: "test-detail", dispatch, acceptedMessage: "ok", errorMessage: "fail" }),
      { wrapper },
    );

    await act(async () => {
      await result.current.mutate();
    });
    await waitFor(() => expect(result.current.errorSummary).toBe("文件过大，超过上传限制"));
    expect(result.current.conflict).toBeNull();
    expect(result.current.taskStatus).toBeNull();

    await act(async () => {
      await result.current.mutate();
    });
    await waitFor(() => expect(dispatch).toHaveBeenCalledTimes(2));
    expect(result.current.errorSummary).toBe("请求失败，请稍后重试");
  });

  it.each([
    [404, "请求的资源不存在或已失效"],
    [413, "文件过大，超过上传限制"],
    [422, "请求参数不完整，请检查后重试"],
    [503, "服务暂时不可用，请稍后重试"],
  ])("dispatch HTTP %i 仅暴露固定摘要", async (status, expected) => {
    const dispatch = vi.fn().mockRejectedValue(new ApiError(`HTTP ${status}`, status, "RAW-/srv/app.py-DSN-SQL-token-secret"));
    const { result } = renderHook(
      () => useAsyncTaskMutation<void>({ scope: `test-${status}`, dispatch, acceptedMessage: "ok", errorMessage: "fail" }),
      { wrapper },
    );
    await act(async () => { await result.current.mutate(); });
    await waitFor(() => expect(result.current.errorSummary).toBe(expected));
  });

  it("合法 reference 可见、伪 reference 丢弃，Query/Mutation cache 均无原始异常", async () => {
    const raw = "RAW-/srv/app.py-DSN-SQL-token-secret";
    const reference = `TASK-ERR-${"A".repeat(32)}`;
    vi.stubGlobal("localStorage", memoryStorage());
    vi.stubGlobal("sessionStorage", memoryStorage());
    const toastError = vi.spyOn(toast, "error");
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const dispatch = vi.fn()
      .mockRejectedValueOnce(new ApiError("HTTP 503", 503, `${raw} ${reference}`))
      .mockResolvedValueOnce(stockAnalysisDispatchFixture);
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({
      ...stockAnalysisTaskDoneFixture,
      status: "failed",
      error_summary: `${raw} TASK-ERR-${"B".repeat(31)}`,
      result: { raw },
    }), { status: 200, headers: { "Content-Type": "application/json" } })));
    const harness = createWrapper();
    const { result } = renderHook(
      () => useAsyncTaskMutation<void>({ scope: "test-public-cache", dispatch, acceptedMessage: "ok", errorMessage: "fail", pollMs: 1 }),
      { wrapper: harness.wrapper },
    );

    await act(async () => { await result.current.mutate(); });
    await waitFor(() => expect(result.current.errorSummary).toBe(`服务暂时不可用，请稍后重试（参考编号 ${reference}）`));
    await act(async () => { await result.current.mutate(); });
    await waitFor(() => expect(result.current.taskStatus).toBe("failed"));
    expect(result.current.errorSummary).toBe("任务执行失败，请重试");

    const errors = harness.queryClient.getMutationCache().getAll().map((entry) => {
      const error = entry.state.error;
      return error instanceof ApiError ? { message: error.message, status: error.status, detail: error.detail } : String(error);
    });
    const cache = JSON.stringify({
      errors,
      queries: harness.queryClient.getQueryCache().getAll().map((entry) => ({ data: entry.state.data, error: String(entry.state.error ?? "") })),
    });
    expect(cache).not.toContain(raw);
    expect(cache).not.toContain("TASK-ERR-BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB");
    expect(JSON.stringify(toastError.mock.calls)).not.toContain(raw);
    expect(JSON.stringify(consoleError.mock.calls)).not.toContain(raw);
    const stores = [globalThis.localStorage, globalThis.sessionStorage];
    const stored = stores.flatMap((storage) =>
      Array.from({ length: storage.length }, (_, index) => {
        const key = storage.key(index);
        return `${key ?? ""}${key ? storage.getItem(key) ?? "" : ""}`;
      }),
    ).join("");
    expect(stored).not.toContain(raw);
  });

  it("Abort 不进入失败态且不 toast；Timeout 保持可识别固定语义", async () => {
    const toastError = vi.spyOn(toast, "error");
    const dispatch = vi.fn()
      .mockRejectedValueOnce(new DOMException("RAW abort secret", "AbortError"))
      .mockRejectedValueOnce(new TimeoutError(20_000));
    const { result } = renderHook(
      () => useAsyncTaskMutation<void>({ scope: "test-abort-timeout", dispatch, acceptedMessage: "ok", errorMessage: "fail" }),
      { wrapper },
    );

    await act(async () => { await result.current.mutate(); });
    await waitFor(() => expect(dispatch).toHaveBeenCalledTimes(1));
    expect(result.current.failed).toBe(false);
    expect(result.current.errorSummary).toBeNull();
    expect(toastError).not.toHaveBeenCalled();

    await act(async () => { await result.current.mutate(); });
    await waitFor(() => expect(dispatch).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(result.current.failed).toBe(true));
    expect(result.current.errorSummary).toBe("请求超时");
    expect(toastError).toHaveBeenCalledTimes(1);
  });
});
