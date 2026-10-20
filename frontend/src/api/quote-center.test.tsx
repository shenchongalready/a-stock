import { act, render, renderHook } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "./client";
import { QuoteProvider, QuoteStore, useQuote, useQuoteCodesRegistration } from "./quote-center";

describe("useQuotes 注册面", () => {
  it("codes 内容未变时，新数组引用不触发重复注销/注册", () => {
    const register = vi.fn();
    const unregister = vi.fn();
    const { rerender, unmount } = renderHook(
      ({ codes }) => useQuoteCodesRegistration(codes, register, unregister),
      { initialProps: { codes: ["600519.SH", "000001.SZ"] } },
    );

    expect(register.mock.calls).toEqual([["600519.SH"], ["000001.SZ"]]);
    register.mockClear();
    unregister.mockClear();

    rerender({ codes: ["600519.SH", "000001.SZ"] });

    expect(register).not.toHaveBeenCalled();
    expect(unregister).not.toHaveBeenCalled();

    unmount();
    expect(unregister.mock.calls).toEqual([["600519.SH"], ["000001.SZ"]]);
  });
});

describe("QuoteStore 行情真态", () => {
  it("价格/时点不变而 status 变化时仍通知订阅者", () => {
    const store = new QuoteStore();
    const listener = vi.fn();
    store.subscribe(listener);
    const base = { ts_code: "600519.SH", status: "OK", price: 1724.5, pct_chg: 2.65, quote_time: "2026-07-18T02:00:00Z" };

    store.setQuotes([base]);
    store.setQuotes([{ ...base, status: "SUSPENDED" }]);

    expect(listener).toHaveBeenCalledTimes(2);
    expect(store.version).toBe(2);
    expect(store.getQuote("600519.SH")?.status).toBe("SUSPENDED");
  });
});

describe("QuoteProvider 市场边界", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("删除 30s session interval，并在 09:15 开始实时态时只立即补一拍", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-07-20T09:14:59+08:00"));
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
    const interval = vi.spyOn(window, "setInterval");
    const get = vi.spyOn(api, "get").mockResolvedValue([
      { ts_code: "600519.SH", status: "OK", price: 1700, quote_time: "2026-07-20T09:15:00" },
    ]);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    function Consumer() {
      useQuote("600519.SH");
      return null;
    }
    const view = render(
      <QueryClientProvider client={client}>
        <QuoteProvider><Consumer /></QuoteProvider>
      </QueryClientProvider>,
    );
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(get).toHaveBeenCalledTimes(1);
    expect(interval.mock.calls.some(([, delay]) => delay === 30_000)).toBe(false);

    await act(async () => vi.advanceTimersByTimeAsync(1_000));
    await act(async () => { await Promise.resolve(); });
    expect(get).toHaveBeenCalledTimes(2);
    expect(interval.mock.calls.some(([, delay]) => delay === 30_000)).toBe(false);
    expect(interval.mock.calls.every(([, delay]) => delay === 5_000)).toBe(true);
    view.unmount();
    client.clear();
  });
});
