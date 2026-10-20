import { describe, it, expect, vi, afterEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { render, screen, waitFor } from "@testing-library/react";
import { PortfolioHoldings, quoteInvalid } from "./PortfolioHoldings";
import { positionsFixture, positionsStoredFixture } from "@/api/msw/portfolio-fixtures";

/**
 * FE-FIX-QUOTE-GUARD:realtime 却无效价(null/0/负)=行情异常——按无效价算出的市值 0/浮亏 -100%
 * 是假象,价格/市值/浮盈全遮「—」+「行情异常」行提示。BE-024 ① 根修后留作纵深防御。
 */
vi.mock("@tanstack/react-virtual", () => ({
  useVirtualizer: (opts: { count: number; estimateSize: () => number }) => ({
    getTotalSize: () => opts.count * opts.estimateSize(),
    getVirtualItems: () =>
      Array.from({ length: opts.count }, (_, index) => ({
        index,
        key: index,
        size: opts.estimateSize(),
        start: index * opts.estimateSize(),
      })),
    measureElement: () => {},
  }),
}));

function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return (
    <MemoryRouter>
      <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    </MemoryRouter>
  );
}

function stubPositions(rows: unknown) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const u = String(input instanceof Request ? input.url : input);
      const body = u.includes("/investment-accounts/positions") ? rows : u.includes("/watchlist") ? [] : {};
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }),
  );
}

// 坏数据行:上游异常返 0 价却标 realtime——后端按 0 价重算出 market_value=0/floating_pnl=-全部成本/-100%。
const badRow = {
  ts_code: "300750.SZ", stock_name: "宁德时代", quantity: 600, avg_cost: 205,
  latest_price: 0, market_value: 0, floating_pnl: -123000, floating_pnl_ratio: -1,
  price_source: "realtime", quote_time: "2026-07-17 10:58:00",
};

describe("quoteInvalid 纯函数", () => {
  it("realtime + null/0/负 → true;正价 → false", () => {
    expect(quoteInvalid({ price_source: "realtime", latest_price: null, current_price: null })).toBe(true);
    expect(quoteInvalid({ price_source: "realtime", latest_price: 0, current_price: null })).toBe(true);
    expect(quoteInvalid({ price_source: "realtime", latest_price: -1.2, current_price: null })).toBe(true);
    expect(quoteInvalid(positionsFixture[0])).toBe(false);
  });

  it("stored 行不判无效(存量价合法·0/null 由存量语义自渲),防御只针对 realtime 假价", () => {
    expect(quoteInvalid({ ...positionsStoredFixture[0], latest_price: 0 })).toBe(false);
    expect(quoteInvalid(positionsStoredFixture[0])).toBe(false);
  });
});

describe("PortfolioHoldings · 坏数据态渲染", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("realtime 0 价行:价格/市值/浮盈全「—」+「行情异常」徽标;不上屏 0.00 价与 -100.00%", async () => {
    stubPositions([positionsFixture[0], badRow]);
    render(<PortfolioHoldings mode="live" />, { wrapper });
    await waitFor(() => expect(screen.getByText("宁德时代")).toBeInTheDocument());

    expect(screen.getByText("行情异常")).toBeInTheDocument();
    // 假象数值不得上屏(全表断言)
    expect(screen.queryByText(/-100\.00%/)).toBeNull();
    expect(screen.queryByText(/-123,000/)).toBeNull();
    // 好行不受影响:茅台价格照常
    expect(screen.getByText(/1,724\.50/)).toBeInTheDocument();
    expect(screen.getAllByText("行情异常")).toHaveLength(1);
  });

  it("全好数据:零「行情异常」", async () => {
    stubPositions(positionsFixture);
    render(<PortfolioHoldings mode="live" />, { wrapper });
    await waitFor(() => expect(screen.getByText("贵州茅台")).toBeInTheDocument());
    expect(screen.queryByText("行情异常")).toBeNull();
  });
});
