import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { valuationPercentileEmptyFixture, valuationPercentileFixture, financialTrendsEmptyFixture, financialTrendsFixture } from "../msw/symbol-fixtures";
import { valuationPercentileSchema } from "../schemas/symbol";
import { financialTrendsSchema } from "../schemas/financial";
import { useValuationPercentile } from "./symbol";
import { useFinancialTrends } from "./stocks";

function makeClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

function wrapperFor(client: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };
}

function json(body: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }));
}

afterEach(() => vi.unstubAllGlobals());

describe("FE-AUDIT-008B · 副证据 hooks 严格边界", () => {
  it.each([null, "", false, true, -1, 1.5])("samples/periods 承重计数拒绝损坏值 %p", (invalid) => {
    expect(valuationPercentileSchema.safeParse({ ...valuationPercentileFixture, samples: invalid }).success).toBe(false);
    expect(financialTrendsSchema.safeParse({ ...financialTrendsFixture, periods: invalid }).success).toBe(false);
  });

  it("两个副端点 500 都进入 query error，不伪装为空", async () => {
    vi.stubGlobal("fetch", vi.fn(() => json({ detail: "upstream failed" }, 500)));
    const client = makeClient();
    const { result } = renderHook(
      () => ({ valuation: useValuationPercentile("600519.SH"), trends: useFinancialTrends("600519.SH") }),
      { wrapper: wrapperFor(client) },
    );
    await waitFor(() => {
      expect(result.current.valuation.isError).toBe(true);
      expect(result.current.trends.isError).toBe(true);
    });
    expect(result.current.valuation.data).toBeUndefined();
    expect(result.current.trends.data).toBeUndefined();
    client.clear();
  });

  it("两个副端点 200 损坏计数都进入 query error，不被 coercion 成 EMPTY", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) =>
        json(
          String(input).includes("valuation-percentile")
            ? { ...valuationPercentileFixture, samples: null }
            : { ...financialTrendsFixture, periods: false },
        ),
      ),
    );
    const client = makeClient();
    const { result } = renderHook(
      () => ({ valuation: useValuationPercentile("600519.SH"), trends: useFinancialTrends("600519.SH") }),
      { wrapper: wrapperFor(client) },
    );
    await waitFor(() => {
      expect(result.current.valuation.isError).toBe(true);
      expect(result.current.trends.isError).toBe(true);
    });
    client.clear();
  });

  it("后端恒有空骨架仍是成功真空，不落错误态", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) =>
        json(String(input).includes("valuation-percentile") ? valuationPercentileEmptyFixture : financialTrendsEmptyFixture),
      ),
    );
    const client = makeClient();
    const { result } = renderHook(
      () => ({ valuation: useValuationPercentile("600519.SH"), trends: useFinancialTrends("600519.SH") }),
      { wrapper: wrapperFor(client) },
    );
    await waitFor(() => {
      expect(result.current.valuation.isSuccess).toBe(true);
      expect(result.current.trends.isSuccess).toBe(true);
    });
    expect(result.current.valuation.data?.samples).toBe(0);
    expect(result.current.trends.data?.periods).toBe(0);
    client.clear();
  });

  it("code 切换会同时 abort 旧估值分位与旧财务趋势请求", async () => {
    const oldSignals = new Map<string, AbortSignal>();
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input instanceof Request ? input.url : input);
        if (!(init?.signal instanceof AbortSignal)) throw new Error("fetch signal missing");
        if (url.includes("600519.SH")) {
          oldSignals.set(url.includes("valuation-percentile") ? "valuation" : "trends", init.signal);
          return new Promise<Response>((_resolve, reject) => {
            init.signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")), { once: true });
          });
        }
        return json(url.includes("valuation-percentile") ? valuationPercentileFixture : financialTrendsFixture);
      }),
    );
    const client = makeClient();
    const { rerender } = renderHook(
      ({ code }) => ({ valuation: useValuationPercentile(code), trends: useFinancialTrends(code) }),
      { initialProps: { code: "600519.SH" }, wrapper: wrapperFor(client) },
    );
    await waitFor(() => expect(oldSignals.size).toBe(2));
    rerender({ code: "000001.SZ" });
    await waitFor(() => {
      expect(oldSignals.get("valuation")?.aborted).toBe(true);
      expect(oldSignals.get("trends")?.aborted).toBe(true);
    });
    client.clear();
  });
});
