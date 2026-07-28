import { describe, it, expect, vi, afterEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { ApiError } from "../client";
import { useDataSync, nullIf404 } from "./ops";

describe("nullIf404 · R1-03 404-only 降级判定", () => {
  it("ApiError 404 → null(端点缺失=诚实降级)", () => {
    expect(nullIf404(new ApiError("HTTP 404", 404, "not found"))).toBeNull();
  });
  it("ApiError 500 → rethrow(故障不吞)", () => {
    const err = new ApiError("HTTP 500", 500, "boom");
    expect(() => nullIf404(err)).toThrow(err);
  });
  it("ApiError 403 → rethrow(权限不吞)", () => {
    expect(() => nullIf404(new ApiError("HTTP 403", 403, "forbidden"))).toThrow("HTTP 403");
  });
  it("非 ApiError(网络 TypeError)→ rethrow", () => {
    expect(() => nullIf404(new TypeError("Failed to fetch"))).toThrow(TypeError);
  });
});

/** fetch stub:按 URL 回 Response,走真 client.request + 真 useDataSync(独立三态注入)。 */
function stubFetch(route: (url: string) => { status: number; body: unknown }) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const { status, body } = route(String(input));
      return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
    }),
  );
}

function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

describe("useDataSync · strategy/coverage 独立三态分流(fetch 注入)", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("全 404 → 两 query 各自 null(诚实空态,不进错误态)", async () => {
    stubFetch(() => ({ status: 404, body: { detail: "not found" } }));
    const { result } = renderHook(() => useDataSync(), { wrapper });
    await waitFor(() => {
      expect(result.current.strategy.isSuccess).toBe(true);
      expect(result.current.coverageSnapshot.isSuccess).toBe(true);
    });
    expect(result.current.strategy.data).toBeNull();
    expect(result.current.coverageSnapshot.data).toBeNull();
    expect(result.current.strategy.isError).toBe(false);
    expect(result.current.coverageSnapshot.isError).toBe(false);
  });

  it("strategy 500、coverage 200 → 仅 strategy 错误,coverage 不被拖垮", async () => {
    stubFetch((url) => (url.includes("/data-sync/strategy") ? { status: 500, body: { detail: "boom" } } : { status: 200, body: { ok: true } }));
    const { result } = renderHook(() => useDataSync(), { wrapper });
    await waitFor(() => {
      expect(result.current.strategy.isError).toBe(true);
      expect(result.current.coverageSnapshot.isSuccess).toBe(true);
    });
    expect(result.current.strategy.error).toBeInstanceOf(ApiError);
    expect((result.current.strategy.error as ApiError).status).toBe(500);
    expect(result.current.coverageSnapshot.data).toEqual({ ok: true });
  });

  it("全 403 → 两 query 各自进错误态不吞(非 admin 由 OpsPage guard 先拦)", async () => {
    stubFetch(() => ({ status: 403, body: { detail: "admin required" } }));
    const { result } = renderHook(() => useDataSync(), { wrapper });
    await waitFor(() => {
      expect(result.current.strategy.isError).toBe(true);
      expect(result.current.coverageSnapshot.isError).toBe(true);
    });
    expect((result.current.strategy.error as ApiError).status).toBe(403);
    expect((result.current.coverageSnapshot.error as ApiError).status).toBe(403);
  });
});
