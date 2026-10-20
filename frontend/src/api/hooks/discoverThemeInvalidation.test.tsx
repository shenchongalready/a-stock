import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useAddThemeMember, useRemoveThemeMember } from "./discover";

function harness() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return { client, wrapper };
}

function response(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

describe("Theme 成员真值失效", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("add/remove 各保持一笔写并按原始 themeId 失效成员与主题", async () => {
    const requests: Array<{ url: string; method: string }> = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      requests.push({ url: String(input instanceof Request ? input.url : input), method: init?.method ?? "GET" });
      return response({ id: 1, theme_id: "07", ts_code: "600519.SH" });
    }));
    const { client, wrapper } = harness();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const { result } = renderHook(() => ({ add: useAddThemeMember("07"), remove: useRemoveThemeMember("07") }), { wrapper });
    await act(async () => {
      await result.current.add.mutateAsync({
        ts_code: "600519.SH", stock_name: null, weight: null, source: "MANUAL", note: null,
      });
      await result.current.remove.mutateAsync("600519.SH");
    });
    expect(requests.map(({ method }) => method)).toEqual(["POST", "DELETE"]);
    expect(invalidate.mock.calls.map(([filters]) => filters)).toEqual([
      { queryKey: ["themes", "07", "members"] }, { queryKey: ["themes"] },
      { queryKey: ["themes", "07", "members"] }, { queryKey: ["themes"] },
    ]);
  });

  it("失败零失效，人工重试只新增原有一笔写", async () => {
    let attempt = 0;
    vi.stubGlobal("fetch", vi.fn(async () => {
      attempt += 1;
      return attempt === 1
        ? response({ detail: "temporary" }, 500)
        : response({ id: 1, theme_id: 7, ts_code: "000001.SZ" });
    }));
    const { client, wrapper } = harness();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const { result } = renderHook(() => useAddThemeMember(7), { wrapper });
    const input = { ts_code: "000001.SZ", stock_name: null, weight: null, source: "MANUAL" as const, note: null };
    await act(async () => {
      await expect(result.current.mutateAsync(input)).rejects.toThrow();
    });
    expect(invalidate).not.toHaveBeenCalled();
    await act(async () => {
      await result.current.mutateAsync(input);
    });
    expect(attempt).toBe(2);
    expect(invalidate.mock.calls.map(([filters]) => filters)).toEqual([
      { queryKey: ["themes", 7, "members"] }, { queryKey: ["themes"] },
    ]);
  });
});
