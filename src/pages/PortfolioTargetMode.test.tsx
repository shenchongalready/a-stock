import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { positionsFixture } from "@/api/msw/portfolio-fixtures";
import { accountOverviewFixture } from "@/api/msw/today-fixtures";
import PortfolioPage from "./PortfolioPage";

vi.mock("@tanstack/react-virtual", () => ({
  useVirtualizer: (opts: { count: number; estimateSize: () => number }) => ({
    getTotalSize: () => opts.count * opts.estimateSize(),
    getVirtualItems: () => Array.from({ length: opts.count }, (_, index) => ({
      index, key: index, size: opts.estimateSize(), start: index * opts.estimateSize(),
    })),
    measureElement: () => {},
  }),
}));

const accounts = [
  { id: 202, account_name: "默认账户", cash_balance: 0, total_assets: 0, is_default: true },
  { id: 203, account_name: "目标测试账户", cash_balance: 0, total_assets: 0 },
];
const liveRows = [{ ...positionsFixture[0], stock_name: "LIVE-POSITION-MARKER" }];

type Call = { method: string; url: URL };

function json(data: unknown) {
  return new Response(JSON.stringify(data), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function installFetch() {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    const method = init?.method ?? "GET";
    calls.push({ method, url });
    if (method !== "GET") throw new Error(`unexpected write ${method} ${url.pathname}`);
    if (url.pathname.endsWith("/investment-accounts/positions")) return json(liveRows);
    if (url.pathname.endsWith("/investment-accounts/overview")) return json(accountOverviewFixture);
    if (url.pathname.endsWith("/investment-accounts")) return json(accounts);
    if (url.pathname.endsWith("/watchlist")) return json([]);
    throw new Error(`unexpected request ${method} ${url.pathname}`);
  }));
  return calls;
}

function renderPortfolio(entries: string[], initialIndex = entries.length - 1) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const router = createMemoryRouter([
    { path: "/portfolio", element: <PortfolioPage /> },
    { path: "/s/:code", element: <div data-testid="symbol-route" /> },
  ], { initialEntries: entries, initialIndex });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return { client, router };
}

function positionReads(calls: Call[]) {
  return calls.filter(({ method, url }) => (
    method === "GET" && url.pathname.endsWith("/investment-accounts/positions")
  ));
}

describe("FE-BACKLOG-021B · 目标模式诚实降级", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("直达 target 保留 URL，零 positions GET、零实盘 marker 与来源", async () => {
    const calls = installFetch();
    const { router } = renderPortfolio(["/portfolio?account=203&mode=target&source=shared"]);

    expect(await screen.findByText("尚无独立目标组合数据源")).toBeInTheDocument();
    expect(screen.getByText("调仓建议仅为计算建议，不代表已保存目标持仓。")).toBeInTheDocument();
    expect(screen.getByText(/仅提供调仓建议，不执行任何真实下单/)).toBeInTheDocument();
    expect(router.state.location.search).toBe("?account=203&mode=target&source=shared");
    expect(positionReads(calls)).toHaveLength(0);
    expect(screen.queryByText("LIVE-POSITION-MARKER")).not.toBeInTheDocument();
    expect(screen.queryByTitle(/investment-accounts\/positions/)).not.toBeInTheDocument();
    expect(screen.queryByText("数量")).not.toBeInTheDocument();
    expect(screen.queryByText("浮动盈亏")).not.toBeInTheDocument();
  });

  it("live 保持一次 positions GET、来源徽标与行导航", async () => {
    const calls = installFetch();
    const { router } = renderPortfolio(["/portfolio?account=203&mode=live"]);

    const marker = await screen.findByText("LIVE-POSITION-MARKER");
    expect(positionReads(calls)).toHaveLength(1);
    expect(screen.getByTitle("来源:持仓(/investment-accounts/positions)")).toBeInTheDocument();
    fireEvent.click(marker);
    await waitFor(() => expect(router.state.location.pathname).toBe("/s/600519.SH"));
  });

  it("live 与 target 切换清除旧行且不放大 positions 请求，参数原样保留", async () => {
    const calls = installFetch();
    const { router } = renderPortfolio(["/portfolio?account=203&mode=live&source=shared"]);
    expect(await screen.findByText("LIVE-POSITION-MARKER")).toBeInTheDocument();
    expect(positionReads(calls)).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "目标" }));
    expect(await screen.findByText("尚无独立目标组合数据源")).toBeInTheDocument();
    expect(screen.queryByText("LIVE-POSITION-MARKER")).not.toBeInTheDocument();
    expect(router.state.location.search).toBe("?account=203&mode=target&source=shared");
    expect(positionReads(calls)).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "实盘" }));
    expect(await screen.findByText("LIVE-POSITION-MARKER")).toBeInTheDocument();
    expect(router.state.location.search).toBe("?account=203&mode=live&source=shared");
    expect(positionReads(calls)).toHaveLength(1);
  });

  it("前进后退按 URL 恢复 live/target，target 不残留旧行或追加 GET", async () => {
    const calls = installFetch();
    const { router } = renderPortfolio([
      "/portfolio?account=203&mode=live&source=history",
      "/portfolio?account=203&mode=target&source=history",
    ]);
    expect(await screen.findByText("尚无独立目标组合数据源")).toBeInTheDocument();
    expect(positionReads(calls)).toHaveLength(0);

    await act(async () => { await router.navigate(-1); });
    expect(await screen.findByText("LIVE-POSITION-MARKER")).toBeInTheDocument();
    expect(positionReads(calls)).toHaveLength(1);

    await act(async () => { await router.navigate(1); });
    expect(await screen.findByText("尚无独立目标组合数据源")).toBeInTheDocument();
    expect(screen.queryByText("LIVE-POSITION-MARKER")).not.toBeInTheDocument();
    expect(router.state.location.search).toBe("?account=203&mode=target&source=history");
    expect(positionReads(calls)).toHaveLength(1);
  });
});
