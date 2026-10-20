import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { QuoteProvider } from "@/api/quote-center";
import { portfolioValuationFixture } from "@/api/msw/fixtures";
import {
  attributionFixture,
  portfolioBacktestFixture,
  rebalanceFixture,
  riskExposureFixture,
  riskSnapshotFixture,
} from "@/api/msw/portfolio-fixtures";
import { accountOverviewFixture, portfolioValuationPercentileFixture } from "@/api/msw/today-fixtures";
import PortfolioPage from "./PortfolioPage";

const userBAccounts = [
  { id: 202, account_name: "B 默认账户", broker_name: "模拟", cash_balance: 0, total_assets: 0, is_default: true },
  { id: 203, account_name: "B 备用账户", broker_name: "模拟", cash_balance: 0, total_assets: 0 },
];

type Call = { url: URL; method: string; body?: unknown };

function json(data: unknown) {
  return new Response(JSON.stringify(data), { status: 200, headers: { "Content-Type": "application/json" } });
}

function responseFor(url: URL, method: string, body: unknown): Response {
  const path = url.pathname;
  if (method === "POST" && /\/investment-accounts\/\d+\/trades$/.test(path)) return json({ ok: true, recorded: true });
  if (method === "POST" && /\/investment-accounts\/\d+\/cash-flows$/.test(path)) {
    return json({ id: 1, account_id: 202, ...(body as object), currency: "CNY", source: "MANUAL", status: "ACTIVE" });
  }
  if (path.endsWith("/investment-accounts/overview")) return json(accountOverviewFixture);
  if (path.endsWith("/investment-accounts/positions")) return json([]);
  if (path.endsWith("/investment-accounts/trades")) return json([]);
  if (path.endsWith("/investment-accounts/cash-flows")) return json([]);
  if (path.endsWith("/investment-accounts/reviews")) return json([]);
  if (path.endsWith("/analytics/portfolio/valuation-percentile")) return json(portfolioValuationPercentileFixture);
  if (path.endsWith("/analytics/portfolio/valuation")) return json(portfolioValuationFixture);
  if (path.endsWith("/analytics/portfolio/risk-exposure")) return json(riskExposureFixture);
  if (path.endsWith("/analytics/portfolio/backtest")) return json(portfolioBacktestFixture);
  if (path.endsWith("/analytics/portfolio/risk-snapshot")) return json(riskSnapshotFixture);
  if (path.endsWith("/analytics/portfolio/attribution")) return json(attributionFixture);
  if (path.endsWith("/analytics/portfolio/rebalance")) return json(rebalanceFixture);
  if (path.endsWith("/watchlist")) return json([]);
  throw new Error(`unexpected request ${method} ${url}`);
}

function renderPortfolio(client: QueryClient, router: ReturnType<typeof createMemoryRouter>) {
  function Wrapper({ children }: { children: ReactNode }) {
    return (
      <QueryClientProvider client={client}>
        <QuoteProvider>{children}</QuoteProvider>
      </QueryClientProvider>
    );
  }
  return render(<RouterProvider router={router} />, { wrapper: Wrapper });
}

describe("FE-FUNC-FIX-010A · 失效账户 URL 网络闸门", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("合法非默认 URL 不改写，请求预算与正常默认路径相同", async () => {
    const calls: Call[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const method = init?.method ?? "GET";
      const body = init?.body ? JSON.parse(String(init.body)) as unknown : undefined;
      calls.push({ url, method, body });
      if (method === "GET" && url.pathname.endsWith("/investment-accounts")) return json(userBAccounts);
      return responseFor(url, method, body);
    }));

    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    const router = createMemoryRouter([{ path: "/portfolio", element: <PortfolioPage /> }], {
      initialEntries: ["/portfolio?account=203&mode=live"],
    });
    renderPortfolio(client, router);

    await waitFor(() => expect(calls.some(({ url }) => url.pathname.endsWith("/investment-accounts/positions"))).toBe(true));
    expect(router.state.location.search).toBe("?account=203&mode=live");
    expect(calls.filter(({ method, url }) => method === "GET" && url.pathname.endsWith("/investment-accounts"))).toHaveLength(1);
    const scopedGets = calls.filter(({ method, url }) => method === "GET" && url.searchParams.has("account_id"));
    expect(scopedGets).toHaveLength(2);
    expect(scopedGets.every(({ url }) => url.searchParams.get("account_id") === "203")).toBe(true);
  });

  it("A 旧 ID 归一前零 scoped GET/POST；归一后十 tab 与两写口只使用 B 默认账户", async () => {
    const calls: Call[] = [];
    let accountReads = 0;
    let resolveFirstAccounts!: (response: Response) => void;
    const firstAccounts = new Promise<Response>((resolve) => { resolveFirstAccounts = resolve; });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const method = init?.method ?? "GET";
      const body = init?.body ? JSON.parse(String(init.body)) as unknown : undefined;
      calls.push({ url, method, body });
      if (method === "GET" && url.pathname.endsWith("/investment-accounts")) {
        accountReads += 1;
        return accountReads === 1 ? firstAccounts : json(userBAccounts);
      }
      return responseFor(url, method, body);
    }));

    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    const router = createMemoryRouter([{ path: "/portfolio", element: <PortfolioPage /> }], {
      initialEntries: ["/portfolio?account=101&mode=live&from=expired-session"],
    });
    renderPortfolio(client, router);

    await waitFor(() => expect(accountReads).toBe(1));
    expect(screen.getByRole("button", { name: "补录成交" })).toBeDisabled();
    expect(screen.queryByRole("tab")).not.toBeInTheDocument();
    expect(calls.some(({ url }) => url.searchParams.get("account_id") === "101")).toBe(false);
    expect(calls.some(({ url }) => /\/investment-accounts\/101\//.test(url.pathname))).toBe(false);

    await act(async () => { resolveFirstAccounts(json(userBAccounts)); });
    await waitFor(() => expect(router.state.location.search).toBe("?account=202&mode=live&from=expired-session"));
    await waitFor(() => expect(calls.some(({ url }) => url.pathname.endsWith("/investment-accounts/positions"))).toBe(true));

    const initialScopedGets = calls.filter(({ method, url }) => method === "GET" && url.searchParams.has("account_id"));
    expect(initialScopedGets).toHaveLength(2);
    expect(initialScopedGets.every(({ url }) => url.searchParams.get("account_id") === "202")).toBe(true);
    expect(accountReads).toBe(1);

    const tabEndpoints: Array<[string, string]> = [
      ["交易流水", "/investment-accounts/trades"],
      ["资金流水", "/investment-accounts/cash-flows"],
      ["交易复盘", "/investment-accounts/reviews"],
      ["组合估值", "/analytics/portfolio/valuation"],
      ["对标", "/analytics/portfolio/backtest"],
      ["回测", "/analytics/portfolio/backtest"],
      ["风险态势", "/analytics/portfolio/risk-snapshot"],
      ["归因", "/analytics/portfolio/attribution"],
      ["调仓建议", "/analytics/portfolio/rebalance"],
    ];
    for (const [tab, endpoint] of tabEndpoints) {
      const before = calls.filter(({ method, url }) => method === "GET" && url.pathname.endsWith(endpoint)).length;
      fireEvent.mouseDown(screen.getByRole("tab", { name: tab }), { button: 0, ctrlKey: false });
      await waitFor(() => {
        const after = calls.filter(({ method, url }) => method === "GET" && url.pathname.endsWith(endpoint)).length;
        expect(after, `${tab} 应触发 ${endpoint}`).toBeGreaterThan(before);
      });
    }

    fireEvent.click(screen.getByRole("button", { name: "补录成交" }));
    fireEvent.change(screen.getByLabelText("日期"), { target: { value: "2026-07-19" } });
    fireEvent.change(screen.getByLabelText("代码"), { target: { value: "600519.SH" } });
    fireEvent.change(screen.getByLabelText("数量"), { target: { value: "100" } });
    fireEvent.change(screen.getByLabelText("成交价"), { target: { value: "1500" } });
    fireEvent.click(screen.getByRole("button", { name: "保存流水" }));
    fireEvent.click(screen.getByRole("button", { name: "再点一次确认" }));
    await waitFor(() => expect(calls.some(({ method, url }) => method === "POST" && url.pathname.endsWith("/investment-accounts/202/trades"))).toBe(true));

    fireEvent.mouseDown(screen.getByRole("tab", { name: "资金流水" }), { button: 0, ctrlKey: false });
    fireEvent.click(screen.getByRole("button", { name: "记一笔" }));
    fireEvent.change(screen.getByLabelText("金额(正数·出金自动记负)"), { target: { value: "1000" } });
    fireEvent.change(screen.getByLabelText("日期(必填)"), { target: { value: "2026-07-19" } });
    const recordButtons = screen.getAllByRole("button", { name: "记一笔" });
    fireEvent.click(recordButtons.at(-1)!);
    fireEvent.click(screen.getByRole("button", { name: "再点一次确认" }));
    await waitFor(() => expect(calls.some(({ method, url }) => method === "POST" && url.pathname.endsWith("/investment-accounts/202/cash-flows"))).toBe(true));

    expect(calls.some(({ url }) => url.searchParams.get("account_id") === "101")).toBe(false);
    expect(calls.some(({ url }) => /\/investment-accounts\/101\//.test(url.pathname))).toBe(false);
    expect(calls.filter(({ method, url }) => method === "GET" && url.searchParams.has("account_id")).every(({ url }) => url.searchParams.get("account_id") === "202")).toBe(true);
  });
});
