import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TimeoutError } from "../client";
import { useScreenerQuery } from "./discover";

const toast = vi.hoisted(() => ({ error: vi.fn(), success: vi.fn(), info: vi.fn() }));
vi.mock("sonner", () => ({ toast }));

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

function ok(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

function abortableFetch(signal: AbortSignal | null | undefined): Promise<Response> {
  return new Promise((_resolve, reject) => {
    signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")), { once: true });
  });
}

describe("useScreenerQuery · 请求取消", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    toast.error.mockReset();
  });

  it("新查询中止旧查询，AbortError 不弹失败 toast", async () => {
    let firstSignal: AbortSignal | null | undefined;
    vi.stubGlobal("fetch", vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
      if (!firstSignal) {
        firstSignal = init?.signal;
        return abortableFetch(init?.signal);
      }
      return Promise.resolve(ok({ query: "第二次", items: [], conditions: [], columns: [], status: "OK" }));
    }));
    const { result } = renderHook(() => useScreenerQuery(), { wrapper });

    let first!: Promise<unknown>;
    act(() => {
      first = result.current.mutateAsync("第一次").catch((error: unknown) => error);
    });
    await waitFor(() => expect(firstSignal).toBeDefined());
    let second: unknown;
    await act(async () => {
      second = await result.current.mutateAsync("第二次");
    });

    expect(firstSignal?.aborted).toBe(true);
    expect((await first) as Error).toMatchObject({ name: "AbortError" });
    expect(second).toMatchObject({ query: "第二次", items: [] });
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("组件卸载会中止未完成查询", async () => {
    let signal: AbortSignal | null | undefined;
    vi.stubGlobal("fetch", vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
      signal = init?.signal;
      return abortableFetch(init?.signal);
    }));
    const { result, unmount } = renderHook(() => useScreenerQuery(), { wrapper });
    let pending!: Promise<unknown>;
    act(() => {
      pending = result.current.mutateAsync("卸载").catch((error: unknown) => error);
    });
    await waitFor(() => expect(signal).toBeDefined());
    unmount();
    expect(signal?.aborted).toBe(true);
    expect((await pending) as Error).toMatchObject({ name: "AbortError" });
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("20 秒超时仍是 TimeoutError 并弹失败 toast", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("fetch", vi.fn((_input: RequestInfo | URL, init?: RequestInit) => abortableFetch(init?.signal)));
    const { result } = renderHook(() => useScreenerQuery(), { wrapper });
    let pending!: Promise<unknown>;
    act(() => {
      pending = result.current.mutateAsync("超时").catch((error: unknown) => error);
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(20_000);
    });
    expect(await pending).toBeInstanceOf(TimeoutError);
    expect(toast.error).toHaveBeenCalledWith("选股解析失败");
  });
});
