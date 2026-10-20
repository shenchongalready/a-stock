import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { investmentAccountsEmptyFixture, investmentAccountsFixture } from "@/api/msw/portfolio-fixtures";
import PortfolioPage from "./PortfolioPage";

const consumerProbe = vi.hoisted(() => ({ stats: vi.fn(), holdings: vi.fn(), trade: vi.fn() }));

vi.mock("@/features/portfolio/PortfolioStats", () => ({
  PortfolioStats: ({ accountId }: { accountId?: string }) => {
    consumerProbe.stats(accountId);
    return <div data-testid="portfolio-stats" data-account={accountId} />;
  },
}));
vi.mock("@/features/portfolio/PortfolioHoldings", () => ({
  PortfolioHoldings: ({ accountId }: { accountId?: string }) => {
    consumerProbe.holdings(accountId);
    return <div data-testid="portfolio-holdings" data-account={accountId} />;
  },
}));
vi.mock("@/features/portfolio/PortfolioLedger", () => ({ PortfolioLedger: () => <div data-testid="portfolio-ledger" /> }));
vi.mock("@/features/portfolio/PortfolioCash", () => ({ PortfolioCash: () => <div data-testid="portfolio-cash" /> }));
vi.mock("@/features/portfolio/PortfolioReview", () => ({ PortfolioReview: () => <div data-testid="portfolio-review" /> }));
vi.mock("@/features/portfolio/PortfolioValuation", () => ({ PortfolioValuation: () => <div data-testid="portfolio-valuation" /> }));
vi.mock("@/features/portfolio/PortfolioBenchmark", () => ({ PortfolioBenchmark: () => <div data-testid="portfolio-benchmark" /> }));
vi.mock("@/features/portfolio/PortfolioBacktest", () => ({ PortfolioBacktest: () => <div data-testid="portfolio-backtest" /> }));
vi.mock("@/features/portfolio/PortfolioRisk", () => ({ PortfolioRisk: () => <div data-testid="portfolio-risk" /> }));
vi.mock("@/features/portfolio/PortfolioAttribution", () => ({ PortfolioAttribution: () => <div data-testid="portfolio-attribution" /> }));
vi.mock("@/features/portfolio/PortfolioRebalance", () => ({ PortfolioRebalance: () => <div data-testid="portfolio-rebalance" /> }));
vi.mock("@/features/portfolio/TradeModal", () => ({
  TradeModal: ({ accountId }: { accountId?: string }) => {
    consumerProbe.trade(accountId);
    return <div data-testid="trade-modal" data-account={accountId} />;
  },
}));

function renderPage(client: QueryClient, entry: string | string[] = "/portfolio", initialIndex?: number) {
  const entries = Array.isArray(entry) ? entry : [entry];
  const router = createMemoryRouter([{ path: "/portfolio", element: <PortfolioPage /> }], {
    initialEntries: entries,
    initialIndex: initialIndex ?? entries.length - 1,
  });
  const navigations: Array<{ action: string; search: string }> = [];
  router.subscribe((state) => navigations.push({ action: state.historyAction, search: state.location.search }));
  const view = render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return { ...view, router, navigations };
}

function queryClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
}

describe("PortfolioPage · 账户列表三态与零账户闭环", () => {
  afterEach(() => vi.unstubAllGlobals());
  beforeEach(() => Object.values(consumerProbe).forEach((probe) => probe.mockClear()));

  it("成功空数组保留页头和建户行动空态，零分析挂载、零补录入口", () => {
    const client = queryClient();
    client.setQueryData(["investment-accounts"], investmentAccountsEmptyFixture);
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    renderPage(client);

    expect(screen.getByRole("heading", { name: "组合" })).toBeInTheDocument();
    expect(screen.getByText("尚未创建投资账户")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "新建账户" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "补录成交" })).toBeDisabled();
    expect(screen.queryByTestId("portfolio-stats")).not.toBeInTheDocument();
    expect(screen.queryByRole("tab")).not.toBeInTheDocument();
    expect(screen.queryByTestId("trade-modal")).not.toBeInTheDocument();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("账户读取 loading 与 error 分开呈现，均不挂载业务消费者", async () => {
    const loadingClient = queryClient();
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => undefined)));
    const loading = renderPage(loadingClient);
    expect(screen.getByRole("status", { name: "加载账户" })).toBeInTheDocument();
    expect(screen.queryByTestId("portfolio-stats")).not.toBeInTheDocument();
    loading.unmount();

    const errorClient = queryClient();
    vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("accounts unavailable"); }));
    renderPage(errorClient);
    expect(await screen.findAllByText("账户读取失败")).toHaveLength(2);
    expect(screen.getByRole("button", { name: "重试" })).toBeEnabled();
    expect(screen.queryByTestId("portfolio-stats")).not.toBeInTheDocument();
    expect(screen.queryByTestId("trade-modal")).not.toBeInTheDocument();
  });

  it("后台刷新期间不使用缓存中的旧账户，刷新失败也不放行旧消费者", async () => {
    const client = queryClient();
    client.setQueryData(["investment-accounts"], [{ id: 101, account_name: "A 的旧账户", is_default: true }]);
    await client.invalidateQueries({ queryKey: ["investment-accounts"] });
    let rejectAccounts!: (reason: Error) => void;
    const accountsResponse = new Promise<Response>((_, reject) => { rejectAccounts = reject; });
    vi.stubGlobal("fetch", vi.fn(() => accountsResponse));

    renderPage(client, "/portfolio?account=101&from=expired-session");
    expect(screen.getByRole("status", { name: "加载账户" })).toBeInTheDocument();
    expect(consumerProbe.stats).not.toHaveBeenCalled();
    expect(consumerProbe.trade).not.toHaveBeenCalled();

    await act(async () => { rejectAccounts(new Error("accounts unavailable")); });
    expect(await screen.findAllByText("账户读取失败")).toHaveLength(2);
    expect(consumerProbe.stats).not.toHaveBeenCalled();
    expect(consumerProbe.trade).not.toHaveBeenCalled();
  });

  it("已有账户保持 URL ?account 与默认账户选择行为", async () => {
    const urlClient = queryClient();
    urlClient.setQueryData(["investment-accounts"], investmentAccountsFixture);
    const first = renderPage(urlClient, "/portfolio?account=2&mode=target");
    expect(screen.queryByTestId("portfolio-stats")).not.toBeInTheDocument();
    expect(screen.getByTestId("portfolio-holdings")).toHaveAttribute("data-account", "2");
    expect(screen.getByRole("tab", { name: "目标持仓" })).toBeInTheDocument();
    expect(screen.getByTestId("trade-modal")).toHaveAttribute("data-account", "2");
    first.unmount();

    const defaultClient = queryClient();
    defaultClient.setQueryData(["investment-accounts"], investmentAccountsFixture);
    renderPage(defaultClient);
    await waitFor(() => expect(screen.getByTestId("portfolio-stats")).toHaveAttribute("data-account", "1"));
  });

  it.each(["", "abc", "999", "-1"])("畸形/不存在/已删除 account=%j 单次 replace 到默认并保留其他参数", async (badId) => {
    const client = queryClient();
    client.setQueryData(["investment-accounts"], investmentAccountsFixture);
    const page = renderPage(client, `/portfolio?account=${encodeURIComponent(badId)}&mode=target&source=shared`);

    await waitFor(() => expect(page.router.state.location.search).toBe("?account=1&mode=target&source=shared"));
    expect(page.navigations.filter((item) => item.action === "REPLACE")).toHaveLength(1);
    expect(screen.getByRole("tab", { name: "目标持仓" })).toBeInTheDocument();
    expect(consumerProbe.stats).not.toHaveBeenCalledWith(badId);
    expect(consumerProbe.holdings).not.toHaveBeenCalledWith(badId);
    expect(consumerProbe.trade).not.toHaveBeenCalledWith(badId);
    expect(screen.queryByTestId("portfolio-stats")).not.toBeInTheDocument();
    expect(screen.getByTestId("portfolio-holdings")).toHaveAttribute("data-account", "1");
  });

  it("A 的旧 URL 回跳到 B 时归一前零旧消费者，合法 B 非默认 URL 不改写", async () => {
    const client = queryClient();
    client.setQueryData(["investment-accounts"], [
      { id: 202, account_name: "B 默认", is_default: true },
      { id: 203, account_name: "B 备用" },
    ]);
    const stale = renderPage(client, "/portfolio?account=101&from=expired-session");
    await waitFor(() => expect(stale.router.state.location.search).toBe("?account=202&from=expired-session"));
    expect(consumerProbe.stats).not.toHaveBeenCalledWith("101");
    expect(consumerProbe.trade).not.toHaveBeenCalledWith("101");
    expect(stale.navigations.filter((item) => item.action === "REPLACE")).toHaveLength(1);
    stale.unmount();

    consumerProbe.stats.mockClear();
    const valid = renderPage(client, "/portfolio?account=203&from=expired-session");
    expect(valid.router.state.location.search).toBe("?account=203&from=expired-session");
    expect(valid.navigations.filter((item) => item.action === "REPLACE")).toHaveLength(0);
    expect(screen.getByTestId("portfolio-stats")).toHaveAttribute("data-account", "203");
  });

  it("零账户清除失效 account，保留 mode/额外参数并维持建户空态", async () => {
    const client = queryClient();
    client.setQueryData(["investment-accounts"], investmentAccountsEmptyFixture);
    const page = renderPage(client, "/portfolio?account=404&mode=target&source=bookmark");

    await waitFor(() => expect(page.router.state.location.search).toBe("?mode=target&source=bookmark"));
    expect(page.navigations.filter((item) => item.action === "REPLACE")).toHaveLength(1);
    expect(screen.getByText("尚未创建投资账户")).toBeInTheDocument();
    expect(screen.queryByTestId("portfolio-stats")).not.toBeInTheDocument();
    expect(screen.queryByTestId("trade-modal")).not.toBeInTheDocument();
  });

  it("replace 后前进后退不循环，也不产生第二次 replace", async () => {
    const client = queryClient();
    client.setQueryData(["investment-accounts"], investmentAccountsFixture);
    const page = renderPage(client, ["/portfolio?account=2", "/portfolio?account=999&mode=target"], 1);
    await waitFor(() => expect(page.router.state.location.search).toBe("?account=1&mode=target"));

    await act(async () => { await page.router.navigate(-1); });
    expect(page.router.state.location.search).toBe("?account=2");
    await act(async () => { await page.router.navigate(1); });
    expect(page.router.state.location.search).toBe("?account=1&mode=target");
    expect(page.navigations.filter((item) => item.action === "REPLACE")).toHaveLength(1);
  });
});
