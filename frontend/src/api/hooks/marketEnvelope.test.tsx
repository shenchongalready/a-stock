import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useEventChains, useHotConcepts, useHotStocks } from "./market";

function makeWrapper(client: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };
}

function ok(body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  }));
}

describe("market envelope hooks", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("保留 hot stocks/concepts 的 items 与 fetched_at", async () => {
    const fetchedAt = "2026-07-18T10:00:00+08:00";
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/hot/stocks")) {
        return ok({ items: [{ ts_code: "600519.SH", name: "贵州茅台" }], fetched_at: fetchedAt });
      }
      return ok({ items: [{ concept: "白酒", stocks: [] }], fetched_at: fetchedAt });
    }));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { result } = renderHook(
      () => ({ stocks: useHotStocks(), concepts: useHotConcepts() }),
      { wrapper: makeWrapper(client) },
    );

    await waitFor(() => expect(result.current.stocks.data?.items).toHaveLength(1));
    await waitFor(() => expect(result.current.concepts.data?.items).toHaveLength(1));
    expect(result.current.stocks.data?.fetched_at).toBe(fetchedAt);
    expect(result.current.concepts.data?.fetched_at).toBe(fetchedAt);
    client.clear();
  });

  it("分页切换取消旧 event chains 请求并保留完整 envelope", async () => {
    let firstSignal: AbortSignal | null | undefined;
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const offset = Number(new URL(String(input)).searchParams.get("offset") ?? 0);
      if (offset === 0) {
        firstSignal = init?.signal;
        return new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener(
            "abort",
            () => reject(new DOMException("Aborted", "AbortError")),
            { once: true },
          );
        });
      }
      return ok({
        rows: [{ id: "page-2", narrative: { name: "第二页" }, catalysts: [] }],
        total: 42,
        limit: 20,
        offset,
        generated_at: "2026-07-18T10:00:00+08:00",
      });
    }));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { result, rerender } = renderHook(
      ({ offset }) => useEventChains({ limit: 20, offset }),
      { initialProps: { offset: 0 }, wrapper: makeWrapper(client) },
    );

    await waitFor(() => expect(firstSignal).toBeDefined());
    rerender({ offset: 20 });
    await waitFor(() => expect(result.current.data?.offset).toBe(20));

    expect(firstSignal?.aborted).toBe(true);
    expect(result.current.data).toMatchObject({
      total: 42,
      limit: 20,
      offset: 20,
      generated_at: "2026-07-18T10:00:00+08:00",
    });
    expect(result.current.data?.rows).toHaveLength(1);
    client.clear();
  });
});
