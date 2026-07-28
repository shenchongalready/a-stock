import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, LONG_TIMEOUT_MS } from "../client";
import { useFactorIcSeries } from "./quant";

afterEach(() => vi.restoreAllMocks());

describe("useFactorIcSeries bench dispatch 超时分档", () => {
  it("显式触发 bench 时给 POST 透传 60s LONG_TIMEOUT_MS", async () => {
    const post = vi.spyOn(api, "post").mockImplementation(() => new Promise<never>(() => undefined));
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );

    const { unmount } = renderHook(() => useFactorIcSeries("mom_20", true), { wrapper });

    await waitFor(() =>
      expect(post).toHaveBeenCalledWith(
        "/quant/factors/bench",
        { factor_ids: ["mom_20"] },
        undefined,
        { timeoutMs: LONG_TIMEOUT_MS },
      ),
    );
    expect(LONG_TIMEOUT_MS).toBe(60_000);

    unmount();
    queryClient.clear();
  });
});
