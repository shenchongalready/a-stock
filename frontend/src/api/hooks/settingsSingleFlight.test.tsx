import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { toast } from "sonner";
import { assertNoSensitiveState } from "@/test/sensitiveStateAudit";
import { api } from "../client";
import { llmProfileConfiguredFixture } from "../msw/ops-fixtures";
import { useCreateLlmProfile, useTestLlmProfile, useUpdateLlmProfile } from "./settings";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

const createInput = {
  name: "并发新建",
  provider: "OPENAI",
  provider_kind: "OFFICIAL" as const,
  model: "gpt-5.4-mini",
  enabled: true,
  is_default: false,
  timeout_seconds: 60,
  max_retries: 2,
  confirm: true as const,
  api_key: "sk-create-one-shot",
};

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

function wrapper(client: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };
}

function client() {
  return new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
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

function assertProfileStateClean(qc: QueryClient, secrets: string[]) {
  assertNoSensitiveState({
    sensitive: secrets.map((value, index) => ({ id: `profile-secret-${index + 1}`, value })),
    queryClient: qc,
    extras: {
      toastSuccess: vi.mocked(toast.success).mock.calls,
      toastError: vi.mocked(toast.error).mock.calls,
      toastInfo: vi.mocked(toast.info).mock.calls,
    },
  });
}

describe("Settings Profile writes · synchronous single-flight", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("create 同 tick 共享同一 Promise，网络与 secretId 只分配一次", async () => {
    vi.stubGlobal("localStorage", memoryStorage());
    vi.stubGlobal("sessionStorage", memoryStorage());
    const pending = deferred<Response>();
    const fetchMock = vi.fn((_input: RequestInfo | URL, _init?: RequestInit) => pending.promise);
    vi.stubGlobal("fetch", fetchMock);
    const qc = client();
    const { result } = renderHook(() => useCreateLlmProfile(), { wrapper: wrapper(qc) });

    let first!: Promise<unknown>;
    let second!: Promise<unknown>;
    act(() => {
      first = result.current.mutateAsync({ scope: 11, body: createInput });
      second = result.current.mutateAsync({ scope: 11, body: { ...createInput, api_key: "sk-must-not-be-copied" } });
    });
    expect(second).toBe(first);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(qc.getMutationCache().getAll().map((row) => row.state.variables)).toEqual([
      expect.objectContaining({ scope: 11, secretId: 1 }),
    ]);
    assertProfileStateClean(qc, ["sk-create-one-shot", "sk-must-not-be-copied"]);
    expect(JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body))).toMatchObject({ api_key: "sk-create-one-shot" });

    pending.resolve(json({ ...llmProfileConfiguredFixture, name: createInput.name }));
    await act(async () => { await first; });
    assertProfileStateClean(qc, ["sk-create-one-shot", "sk-must-not-be-copied"]);
  });

  it("update 按不可变 profile ID 分桶；同 ID 同 tick 一次，失败释放后人工重试只加一次", async () => {
    vi.stubGlobal("localStorage", memoryStorage());
    vi.stubGlobal("sessionStorage", memoryStorage());
    let calls = 0;
    const fetchMock = vi.fn(async () => {
      calls += 1;
      return calls === 1
        ? json({ detail: "invalid profile" }, 400)
        : json({ ...llmProfileConfiguredFixture, name: "重试成功" });
    });
    vi.stubGlobal("fetch", fetchMock);
    const qc = client();
    const { result } = renderHook(() => useUpdateLlmProfile(), { wrapper: wrapper(qc) });
    const body = { ...createInput, name: "首次失败" };

    let first!: Promise<unknown>;
    let second!: Promise<unknown>;
    act(() => {
      first = result.current.mutateAsync({ id: 7, body });
      second = result.current.mutateAsync({ id: 7, body: { ...body, api_key: "sk-not-copied" } });
    });
    expect(second).toBe(first);
    await expect(first).rejects.toThrow("HTTP 400");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    assertProfileStateClean(qc, ["sk-create-one-shot", "sk-not-copied"]);

    await act(async () => {
      await result.current.mutateAsync({ id: 7, body: { ...body, name: "重试成功", api_key: "" } });
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    assertProfileStateClean(qc, ["sk-create-one-shot", "sk-not-copied"]);
  });

  it("自定义 mutate 写失败由包装器消费 rejection，不产生未处理 Promise", async () => {
    const fetchMock = vi.fn(async () => json({ detail: "invalid profile" }, 400));
    vi.stubGlobal("fetch", fetchMock);
    const unhandled = vi.fn();
    window.addEventListener("unhandledrejection", unhandled);
    const qc = client();
    const { result } = renderHook(() => useCreateLlmProfile(), { wrapper: wrapper(qc) });

    act(() => { result.current.mutate({ scope: 23, body: createInput }); });
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("新建 Profile 失败"));
    await Promise.resolve();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(unhandled).not.toHaveBeenCalled();
    assertProfileStateClean(qc, [createInput.api_key]);
    window.removeEventListener("unhandledrejection", unhandled);
  });
});

describe("Settings Profile connectivity · owned timeout and single-flight", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("60 秒 Profile 的 25 秒响应不被默认 20 秒中止，并显式传 65 秒请求时限", async () => {
    vi.useFakeTimers();
    let signal: AbortSignal | undefined;
    vi.stubGlobal("fetch", vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
      signal = init?.signal ?? undefined;
      return new Promise<Response>((resolve) => {
        setTimeout(() => resolve(json({ ok: true, provider: "OPENAI", model: "gpt-5.4-mini", latency_ms: 25_000 })), 25_000);
      });
    }));
    const post = vi.spyOn(api, "post");
    const qc = client();
    const { result } = renderHook(() => useTestLlmProfile(), { wrapper: wrapper(qc) });

    let request!: Promise<unknown>;
    act(() => { request = result.current.mutateAsync({ profileId: 7, timeoutSeconds: 60 }); });
    await vi.advanceTimersByTimeAsync(20_000);
    expect(signal?.aborted).toBe(false);
    expect(post).toHaveBeenCalledWith("/config/llm/profiles/7/test", {}, undefined, { timeoutMs: 65_000 });
    await vi.advanceTimersByTimeAsync(5_000);
    await act(async () => { await request; });
    expect(signal?.aborted).toBe(false);
  });

  it("同 Profile 双测试共享一次 POST；成功后只精确失效列表一次", async () => {
    const pending = deferred<Response>();
    const fetchMock = vi.fn(() => pending.promise);
    vi.stubGlobal("fetch", fetchMock);
    const qc = client();
    const invalidate = vi.spyOn(qc, "invalidateQueries");
    const { result } = renderHook(() => useTestLlmProfile(), { wrapper: wrapper(qc) });

    let first!: Promise<unknown>;
    let second!: Promise<unknown>;
    act(() => {
      first = result.current.mutateAsync({ profileId: 7, timeoutSeconds: 60 });
      second = result.current.mutateAsync({ profileId: 7, timeoutSeconds: 60 });
    });
    expect(second).toBe(first);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    pending.resolve(json({ ok: true }));
    await act(async () => { await first; });
    expect(invalidate).toHaveBeenCalledTimes(1);
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["settings", "llm-profiles"], exact: true });
    assertProfileStateClean(qc, [createInput.api_key]);
  });

  it("不同 Profile 测试按 ID 并行，不错误共用首个请求", async () => {
    const firstPending = deferred<Response>();
    const secondPending = deferred<Response>();
    const fetchMock = vi.fn()
      .mockImplementationOnce(() => firstPending.promise)
      .mockImplementationOnce(() => secondPending.promise);
    vi.stubGlobal("fetch", fetchMock);
    const qc = client();
    const { result } = renderHook(() => useTestLlmProfile(), { wrapper: wrapper(qc) });

    let first!: Promise<unknown>;
    let second!: Promise<unknown>;
    act(() => {
      first = result.current.mutateAsync({ profileId: 7, timeoutSeconds: 60 });
      second = result.current.mutateAsync({ profileId: 8, timeoutSeconds: 60 });
    });
    expect(second).not.toBe(first);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain("/config/llm/profiles/7/test");
    expect(String(fetchMock.mock.calls[1]?.[0])).toContain("/config/llm/profiles/8/test");

    secondPending.resolve(json({ ok: true }));
    firstPending.resolve(json({ ok: true }));
    await act(async () => { await Promise.all([first, second]); });
  });

  it.each([
    [5, 10_000],
    [300, 305_000],
  ])("接受 %i 秒严格边界并换算为 %i ms", async (timeoutSeconds, timeoutMs) => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ ok: true })));
    const post = vi.spyOn(api, "post");
    const qc = client();
    const { result } = renderHook(() => useTestLlmProfile(), { wrapper: wrapper(qc) });
    await act(async () => { await result.current.mutateAsync({ profileId: timeoutSeconds, timeoutSeconds }); });
    expect(post).toHaveBeenCalledWith(`/config/llm/profiles/${timeoutSeconds}/test`, {}, undefined, { timeoutMs });
  });

  it.each([4, 301, 5.5])("拒绝非法 Profile timeout=%s，网络请求为零", async (timeoutSeconds) => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const qc = client();
    const { result } = renderHook(() => useTestLlmProfile(), { wrapper: wrapper(qc) });
    await expect(result.current.mutateAsync({ profileId: 7, timeoutSeconds })).rejects.toThrow("5–300");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("Timeout 与 Abort 分别诚实提示，失败 settle 后允许人工重试", async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn((_input: RequestInfo | URL, init?: RequestInit) => new Promise<Response>((_resolve, reject) => {
      init?.signal?.addEventListener("abort", () => reject(new DOMException("timed out", "AbortError")), { once: true });
    }));
    vi.stubGlobal("fetch", fetchMock);
    const qc = client();
    const invalidate = vi.spyOn(qc, "invalidateQueries");
    const { result } = renderHook(() => useTestLlmProfile(), { wrapper: wrapper(qc) });
    const timedOut = result.current.mutateAsync({ profileId: 7, timeoutSeconds: 5 });
    const rejection = expect(timedOut).rejects.toThrow("请求超时");
    await vi.advanceTimersByTimeAsync(10_000);
    await rejection;
    expect(toast.error).toHaveBeenCalledWith("Profile 连通测试超时");
    expect(invalidate).toHaveBeenCalledTimes(1);
    expect(invalidate).toHaveBeenLastCalledWith({ queryKey: ["settings", "llm-profiles"], exact: true });
    assertProfileStateClean(qc, [createInput.api_key]);

    vi.useRealTimers();
    const retryFetch = vi.fn()
      .mockRejectedValueOnce(new DOMException("cancelled", "AbortError"))
      .mockResolvedValueOnce(json({ ok: true }));
    vi.stubGlobal("fetch", retryFetch);
    await expect(result.current.mutateAsync({ profileId: 7, timeoutSeconds: 5 })).rejects.toMatchObject({ name: "AbortError" });
    expect(toast.info).toHaveBeenCalledWith("Profile 连通测试已取消");
    expect(invalidate).toHaveBeenCalledTimes(2);
    await act(async () => { await result.current.mutateAsync({ profileId: 7, timeoutSeconds: 5 }); });
    expect(retryFetch).toHaveBeenCalledTimes(2);
    expect(invalidate).toHaveBeenCalledTimes(3);
    assertProfileStateClean(qc, [createInput.api_key]);
  });
});
