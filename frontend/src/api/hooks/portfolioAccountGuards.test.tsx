import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  usePortfolioAttribution,
  usePortfolioBacktest,
  usePortfolioValuationPercentile,
  useRebalance,
} from "./portfolio";

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

describe("portfolio account_id guards", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("真实零账户时 valuation-percentile/backtest/attribution/rebalance 全部零 GET", () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    const { result } = renderHook(() => [
      usePortfolioValuationPercentile(undefined),
      usePortfolioBacktest(undefined),
      usePortfolioAttribution(undefined),
      useRebalance(undefined),
    ], { wrapper });

    for (const query of result.current) {
      expect(query.fetchStatus).toBe("idle");
      expect(query.isPending).toBe(true);
    }
    expect(fetchSpy).not.toHaveBeenCalled();
  });
});
