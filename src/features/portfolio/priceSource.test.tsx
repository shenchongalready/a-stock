import { describe, it, expect, vi, afterEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { render, screen, waitFor } from "@testing-library/react";
import { PortfolioHoldings, priceSourceSummary } from "./PortfolioHoldings";
import { positionRowSchema } from "@/api/schemas/portfolio";
import { positionsFixture, positionsStoredFixture } from "@/api/msw/portfolio-fixtures";

/**
 * FE-F4-PRICE-SOURCE(FUNC-004 P1-2):行情失败回退存量价必须诚实标注——
 * 后端 price_source="stored"/quote_time=null(account_workspace_service:344);
 * stored → 列头「存量价」+行级「历史价」徽标+顶部提示条;realtime → 全不渲 + 显行情时点。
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

describe("schema/纯函数", () => {
  it("positionRowSchema 接两字段;stored fixture 镜像真形(quote_time 全 null)", () => {
    const live = positionRowSchema.parse(positionsFixture[0]);
    expect(live.price_source).toBe("realtime");
    expect(live.quote_time).toBe("2026-07-17 10:58:00");
    const stored = positionRowSchema.parse(positionsStoredFixture[0]);
    expect(stored.price_source).toBe("stored");
    expect(stored.quote_time).toBeNull();
  });

  it("priceSourceSummary:全 stored / 混合 / 全 realtime / 空表", () => {
    expect(priceSourceSummary(positionsStoredFixture)).toEqual({ anyStored: true, allStored: true, quoteTime: null });
    const mixed = [positionsFixture[0], positionsStoredFixture[1]];
    expect(priceSourceSummary(mixed)).toEqual({ anyStored: true, allStored: false, quoteTime: "2026-07-17 10:58:00" });
    expect(priceSourceSummary(positionsFixture)).toMatchObject({ anyStored: false, allStored: false });
    expect(priceSourceSummary([])).toEqual({ anyStored: false, allStored: false, quoteTime: null });
  });
});

describe("PortfolioHoldings · stored 标识渲染", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("全 stored:列头「存量价」+ 每行「历史价」徽标 + 顶条「行情中断」;quote_time=null 不渲时点", async () => {
    stubPositions(positionsStoredFixture);
    render(<PortfolioHoldings mode="live" />, { wrapper });
    await waitFor(() => expect(screen.getByText("贵州茅台")).toBeInTheDocument());

    expect(screen.getByText("存量价")).toBeInTheDocument();
    expect(screen.queryByText("现价")).toBeNull();
    expect(screen.getAllByText("历史价")).toHaveLength(positionsStoredFixture.length);
    expect(screen.getByText("行情中断 · 显示最近存量价(市值/浮盈按存量价计算)")).toBeInTheDocument();
    expect(screen.queryByText(/行情时点/)).toBeNull(); // quote_time 全 null,不造时点
  });

  it("全 realtime:列头「现价」、零徽标零顶条、显「行情时点」", async () => {
    stubPositions(positionsFixture);
    render(<PortfolioHoldings mode="live" />, { wrapper });
    await waitFor(() => expect(screen.getByText("贵州茅台")).toBeInTheDocument());

    expect(screen.getByText("现价")).toBeInTheDocument();
    expect(screen.queryByText("存量价")).toBeNull();
    expect(screen.queryByText("历史价")).toBeNull();
    expect(screen.queryByText(/行情中断/)).toBeNull();
    expect(screen.getByText("行情时点 2026-07-17 10:58:00")).toBeInTheDocument();
  });

  it("混合(一行 stored):列头保持「现价」,仅 stored 行徽标,顶条为「部分缺失」文案", async () => {
    stubPositions([positionsFixture[0], positionsStoredFixture[1]]);
    render(<PortfolioHoldings mode="live" />, { wrapper });
    await waitFor(() => expect(screen.getByText("宁德时代")).toBeInTheDocument());

    expect(screen.getByText("现价")).toBeInTheDocument();
    expect(screen.getAllByText("历史价")).toHaveLength(1);
    expect(screen.getByText(/部分标的行情缺失/)).toBeInTheDocument();
  });
});
