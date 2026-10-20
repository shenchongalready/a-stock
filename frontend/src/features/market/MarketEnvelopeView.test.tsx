import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { HotStocksCard } from "./HotStocksCard";
import { MarketEventsTab } from "./MarketEventsTab";
import { MarketRankTab } from "./MarketRankTab";

function ok(body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  }));
}

function makeWrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return function Wrapper({ children }: { children: ReactNode }) {
    return (
      <QueryClientProvider client={client}>
        <MemoryRouter>{children}</MemoryRouter>
      </QueryClientProvider>
    );
  };
}

describe("market envelope views", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("热股与概念榜展示 envelope 的 fetched_at 新鲜度", async () => {
    const fetchedAt = new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString();
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/hot/stocks")) return ok({ items: [{ ts_code: "600519.SH", name: "贵州茅台" }], fetched_at: fetchedAt });
      if (url.includes("/hot/concepts")) return ok({ items: [{ concept: "白酒", stocks: [] }], fetched_at: fetchedAt });
      return ok([]);
    }));
    const Wrapper = makeWrapper();

    const first = render(<HotStocksCard />, { wrapper: Wrapper });
    expect(await screen.findByText("2 小时前")).toBeInTheDocument();
    first.unmount();
    render(<MarketRankTab />, { wrapper: makeWrapper() });
    await waitFor(() => expect(screen.getAllByText("2 小时前")).toHaveLength(2));
  });

  it("事件链按 envelope 总量翻页且 DOM 只保留当前页", async () => {
    const generatedAt = new Date(Date.now() - 60 * 60 * 1000).toISOString();
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = new URL(String(input));
      const offset = Number(url.searchParams.get("offset") ?? 0);
      const count = Math.min(20, 42 - offset);
      return ok({
        rows: Array.from({ length: count }, (_, i) => ({
          id: `chain-${offset + i + 1}`,
          narrative: { name: `事件链 ${offset + i + 1}` },
          catalysts: [],
        })),
        total: 42,
        limit: 20,
        offset,
        generated_at: generatedAt,
      });
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<MarketEventsTab />, { wrapper: makeWrapper() });

    expect(await screen.findByText("已显示 1–20/42（每页 20 条）")).toBeInTheDocument();
    expect(screen.getByText("事件链 1")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    expect(await screen.findByText("已显示 21–40/42（每页 20 条）")).toBeInTheDocument();
    expect(screen.queryByText("事件链 1")).not.toBeInTheDocument();
    expect(screen.getByText("事件链 21")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    expect(await screen.findByText("已显示 41–42/42（每页 20 条）")).toBeInTheDocument();
    expect(screen.queryByText("事件链 21")).not.toBeInTheDocument();
    expect(screen.getByText("事件链 42")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "下一页" })).toBeDisabled();
    expect(fetchMock).toHaveBeenCalledTimes(3);
    await waitFor(() => expect(screen.getByText("1 小时前")).toBeInTheDocument());
  });
});
