import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useEvaluateRecommendations } from "./research";

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

describe("useEvaluateRecommendations · role guard", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("普通 USER 即使误调用也零 POST", async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    const { result } = renderHook(() => useEvaluateRecommendations("USER"), { wrapper });

    await act(async () => {
      await expect(result.current.mutateAsync(undefined)).rejects.toThrow("仅管理员可执行评估回填");
    });

    expect(fetchSpy).not.toHaveBeenCalled();
    await waitFor(() => expect(result.current.isError).toBe(true));
  });

  it("ADMIN 大小写不敏感且只发一次真实评估 POST", async () => {
    const fetchSpy = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) =>
      new Response(JSON.stringify({ evaluated_count: 4, results: [] }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchSpy);
    const { result } = renderHook(() => useEvaluateRecommendations("AdMiN"), { wrapper });

    await act(async () => {
      await result.current.mutateAsync(undefined);
    });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(String(fetchSpy.mock.calls[0]?.[0])).toContain("/recommendations/evaluate");
    expect(fetchSpy.mock.calls[0]?.[1]?.method).toBe("POST");
  });
});
