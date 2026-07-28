import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  AUTO_THEME_CANDIDATES_KEY,
  useAutoThemeCandidateAction,
  useAutoThemeCandidates,
  useThemes,
} from "./discover";

const toast = vi.hoisted(() => ({ error: vi.fn(), success: vi.fn() }));
vi.mock("sonner", () => ({ toast }));

const candidate = { id: 51, name: "机器人", kind: "AUTO", status: "ACTIVE", member_count: 0, avg_pct_chg: null };
const systemTheme = { id: 1, name: "AI 算力", kind: "SYSTEM", status: "ACTIVE", member_count: 10, avg_pct_chg: 1.2 };
const page = { rows: [candidate], total: 1, limit: 50, offset: 0 };

function makeClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
}

function wrapper(client: QueryClient) {
  return ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

function response(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
  return { promise, resolve };
}

describe("K-31 AUTO 候选 hooks", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    toast.error.mockReset();
    toast.success.mockReset();
  });

  it("disabled 时零 GET；ADMIN 请求固定参数、完整 query key 与 AbortSignal", async () => {
    const fetchMock = vi.fn(() => Promise.resolve(response(page)));
    vi.stubGlobal("fetch", fetchMock);
    const { result, rerender } = renderHook(
      ({ enabled }) => useAutoThemeCandidates(enabled, 0),
      { initialProps: { enabled: false }, wrapper: wrapper(makeClient()) },
    );
    expect(fetchMock).not.toHaveBeenCalled();
    rerender({ enabled: true });
    await waitFor(() => expect(result.current.data?.total).toBe(1));
    const [input, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    const url = new URL(input);
    expect(url.pathname).toBe("/api/admin/themes/auto-candidates");
    expect(Object.fromEntries(url.searchParams)).toEqual({ status: "ACTIVE", limit: "50", offset: "0" });
    expect(init.signal).toBeInstanceOf(AbortSignal);
    expect(result.current.dataUpdatedAt).toBeGreaterThan(0);
  });

  it("快速换页会取消旧页请求，旧响应不能覆盖", async () => {
    const pending = deferred<Response>();
    let oldSignal: AbortSignal | undefined;
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const offset = new URL(String(input)).searchParams.get("offset");
      if (offset === "50") {
        oldSignal = init?.signal as AbortSignal;
        return pending.promise;
      }
      return Promise.resolve(response({ ...page, total: 51 }));
    });
    vi.stubGlobal("fetch", fetchMock);
    const { result, rerender } = renderHook(
      ({ offset }) => useAutoThemeCandidates(true, offset),
      { initialProps: { offset: 0 }, wrapper: wrapper(makeClient()) },
    );
    await waitFor(() => expect(result.current.data?.total).toBe(51));
    rerender({ offset: 50 });
    await waitFor(() => expect(oldSignal).toBeDefined());
    rerender({ offset: 0 });
    await waitFor(() => expect(oldSignal?.aborted).toBe(true));
    pending.resolve(response({ rows: [{ ...candidate, id: 1 }], total: 51, limit: 50, offset: 50 }));
    expect(result.current.data?.offset).toBe(0);
  });

  it("普通 themes 即使收到 AUTO 也隐藏坏项", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(response([systemTheme, candidate]))));
    const { result } = renderHook(() => useThemes(), { wrapper: wrapper(makeClient()) });
    await waitFor(() => expect(result.current.data).toHaveLength(1));
    expect(result.current.data?.[0]?.kind).toBe("SYSTEM");
  });

  it("同候选 adopt↔reject 同步单飞只接受第一意图", async () => {
    const pending = deferred<Response>();
    const fetchMock = vi.fn((_input: RequestInfo | URL, _init?: RequestInit) => pending.promise);
    vi.stubGlobal("fetch", fetchMock);
    const { result } = renderHook(() => useAutoThemeCandidateAction(), { wrapper: wrapper(makeClient()) });
    let first!: Promise<unknown>;
    let second!: Promise<unknown>;
    act(() => {
      first = result.current.mutateAsync({ id: 51, intent: "adopt" });
      second = result.current.mutateAsync({ id: 51, intent: "reject" });
    });
    expect(second).toBe(first);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain("/admin/themes/51/adopt");
    pending.resolve(response({ ...candidate, kind: "SYSTEM" }));
    await act(async () => { await Promise.all([first, second]); });
    expect(toast.success).toHaveBeenCalledTimes(1);
  });

  it("不同候选按 ID 并行，pendingIds 与动作路径各自独立", async () => {
    const firstPending = deferred<Response>();
    const secondPending = deferred<Response>();
    const fetchMock = vi.fn()
      .mockImplementationOnce(() => firstPending.promise)
      .mockImplementationOnce(() => secondPending.promise);
    vi.stubGlobal("fetch", fetchMock);
    const { result } = renderHook(() => useAutoThemeCandidateAction(), { wrapper: wrapper(makeClient()) });

    let first!: Promise<unknown>;
    let second!: Promise<unknown>;
    act(() => {
      first = result.current.mutateAsync({ id: 51, intent: "adopt" });
      second = result.current.mutateAsync({ id: 52, intent: "reject" });
    });
    expect(second).not.toBe(first);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(result.current.pendingIds).toEqual(new Set(["51", "52"]));
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain("/admin/themes/51/adopt");
    expect(String(fetchMock.mock.calls[1]?.[0])).toContain("/admin/themes/52/reject");

    firstPending.resolve(response({ ...candidate, kind: "SYSTEM" }));
    secondPending.resolve(response({ ...candidate, id: 52, status: "ARCHIVED" }));
    await act(async () => { await Promise.all([first, second]); });
    await waitFor(() => expect(result.current.pendingIds.size).toBe(0));
  });

  it("失败按候选释放锁，人工重试只新增一条 POST", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(response({ detail: "RAW-/srv/token" }, 500))
      .mockResolvedValueOnce(response({ ...candidate, status: "ARCHIVED" }));
    vi.stubGlobal("fetch", fetchMock);
    const { result } = renderHook(() => useAutoThemeCandidateAction(), { wrapper: wrapper(makeClient()) });
    await act(async () => { await expect(result.current.mutateAsync({ id: 51, intent: "reject" })).rejects.toThrow("HTTP 500"); });
    await waitFor(() => expect(result.current.pendingIds.has("51")).toBe(false));
    await act(async () => { await result.current.mutateAsync({ id: 51, intent: "reject" }); });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(JSON.stringify(toast.error.mock.calls)).not.toContain("RAW-/srv/token");
  });

  it.each([400, 404])("%s 仅刷新候选真值且不泄漏 detail", async (status) => {
    const client = makeClient();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(response({ detail: "RAW-SQL-token" }, status))));
    const { result } = renderHook(() => useAutoThemeCandidateAction(), { wrapper: wrapper(client) });
    await act(async () => { await expect(result.current.mutateAsync({ id: 51, intent: "adopt" })).rejects.toThrow(`HTTP ${status}`); });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: AUTO_THEME_CANDIDATES_KEY });
    expect(invalidate).not.toHaveBeenCalledWith({ queryKey: ["themes"] });
    expect(JSON.stringify(toast.error.mock.calls)).not.toContain("RAW-SQL-token");
  });
});
