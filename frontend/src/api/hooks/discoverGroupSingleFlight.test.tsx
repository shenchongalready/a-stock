import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useCreateWatchlistGroup } from "./discover";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const input = { name: "事件跟踪", description: null, kind: "CUSTOM", theme_id: null, sort_order: 100, status: "ACTIVE" as const };
const created = { id: 9, ...input };

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
  return { promise, resolve };
}

describe("useCreateWatchlistGroup · 同步 single-flight", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("同 tick 两次提交共享同一 promise，网络面仅一次 POST", async () => {
    const pending = deferred<Response>();
    const fetchMock = vi.fn(() => pending.promise);
    vi.stubGlobal("fetch", fetchMock);
    const { result } = renderHook(() => useCreateWatchlistGroup(), { wrapper });
    let first!: Promise<unknown>;
    let second!: Promise<unknown>;
    act(() => {
      first = result.current.mutateAsync(input);
      second = result.current.mutateAsync(input);
    });
    expect(second).toBe(first);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    pending.resolve(new Response(JSON.stringify(created), { status: 200, headers: { "Content-Type": "application/json" } }));
    await act(async () => { await Promise.all([first, second]); });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("失败 settle 后释放锁，人工重试只新增一次 POST", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: "boom" }), { status: 500, headers: { "Content-Type": "application/json" } }))
      .mockResolvedValueOnce(new Response(JSON.stringify(created), { status: 200, headers: { "Content-Type": "application/json" } }));
    vi.stubGlobal("fetch", fetchMock);
    const { result } = renderHook(() => useCreateWatchlistGroup(), { wrapper });
    await act(async () => { await expect(result.current.mutateAsync(input)).rejects.toThrow("HTTP 500"); });
    await waitFor(() => expect(result.current.isError).toBe(true));
    await act(async () => { await result.current.mutateAsync(input); });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
