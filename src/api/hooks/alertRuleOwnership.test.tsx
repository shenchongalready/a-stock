import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useCreateAlertRule } from "./decision";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const input = {
  ts_code: "600519.SH",
  stock_name: "贵州茅台",
  rule_type: "PRICE_REACH_BUY" as const,
  comparator: "LTE" as const,
  threshold_value: 1685,
  cooldown_seconds: 3600,
  valid_until: null,
  status: "ACTIVE" as const,
};
const created = {
  id: 91, ...input, evaluation_status: "WIRED",
  last_distance: 0.0234, last_distance_unit: "relative_ratio", last_distance_pct: 0.0234,
};

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
  return { promise, resolve };
}

function makeWrapper(client: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };
}

function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
}

describe("useCreateAlertRule · 同步 single-flight", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("同 tick 双提交共享 Promise，POST 与列表失效都只有一次", async () => {
    const pending = deferred<Response>();
    const fetchMock = vi.fn(() => pending.promise);
    vi.stubGlobal("fetch", fetchMock);
    const client = new QueryClient({ defaultOptions: { mutations: { retry: false }, queries: { retry: false } } });
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const { result } = renderHook(() => useCreateAlertRule(), { wrapper: makeWrapper(client) });
    const winnerSuccess = vi.fn();
    const followerSuccess = vi.fn();
    let first!: Promise<unknown>;
    let second!: Promise<unknown>;
    act(() => {
      first = result.current.mutateAsync(input, "create:11", { onSuccess: winnerSuccess });
      second = result.current.mutateAsync(
        { ...input, threshold_value: 999 },
        "create:11",
        { onSuccess: followerSuccess },
      );
    });
    expect(second).toBe(first);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    pending.resolve(json(created));
    await act(async () => { await Promise.all([first, second]); });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [, init] = fetchMock.mock.calls[0] as unknown as [RequestInfo | URL, RequestInit];
    expect(JSON.parse(String(init.body))).toMatchObject({ threshold_value: 1685 });
    expect(winnerSuccess).toHaveBeenCalledTimes(1);
    expect(followerSuccess).not.toHaveBeenCalled();
    expect(invalidate).toHaveBeenCalledTimes(1);
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["alert-rules"] });
  });

  it("不同 generation 可并行并各自提交首意图", async () => {
    const firstPending = deferred<Response>();
    const secondPending = deferred<Response>();
    const fetchMock = vi.fn()
      .mockImplementationOnce(() => firstPending.promise)
      .mockImplementationOnce(() => secondPending.promise);
    vi.stubGlobal("fetch", fetchMock);
    const client = new QueryClient({ defaultOptions: { mutations: { retry: false }, queries: { retry: false } } });
    const { result } = renderHook(() => useCreateAlertRule(), { wrapper: makeWrapper(client) });

    let first!: Promise<unknown>;
    let second!: Promise<unknown>;
    act(() => {
      first = result.current.mutateAsync(input, "create:21");
      second = result.current.mutateAsync({ ...input, threshold_value: 1700 }, "create:22");
    });
    expect(second).not.toBe(first);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    const [, firstInit] = fetchMock.mock.calls[0] as unknown as [RequestInfo | URL, RequestInit];
    const [, secondInit] = fetchMock.mock.calls[1] as unknown as [RequestInfo | URL, RequestInit];
    expect(JSON.parse(String(firstInit.body))).toMatchObject({ threshold_value: 1685 });
    expect(JSON.parse(String(secondInit.body))).toMatchObject({ threshold_value: 1700 });

    firstPending.resolve(json(created));
    secondPending.resolve(json({ ...created, id: 92, threshold_value: 1700 }));
    await act(async () => { await Promise.all([first, second]); });
  });

  it("失败 settle 释放锁，人工重试只新增一次 POST", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(json({ detail: "boom" }, 500))
      .mockResolvedValueOnce(json(created));
    vi.stubGlobal("fetch", fetchMock);
    const client = new QueryClient({ defaultOptions: { mutations: { retry: false }, queries: { retry: false } } });
    const { result } = renderHook(() => useCreateAlertRule(), { wrapper: makeWrapper(client) });
    await act(async () => { await expect(result.current.mutateAsync(input, "create:retry")).rejects.toThrow("服务暂时不可用"); });
    await act(async () => { await result.current.mutateAsync(input, "create:retry"); });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
