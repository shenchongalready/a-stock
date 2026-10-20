import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useAddTrade } from "@/api/hooks/portfolio";
import { TradeModal } from "./TradeModal";

function makeClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
}

function wrapperFor(client: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };
}

function stubTradePost() {
  const bodies: Record<string, unknown>[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
    bodies.push(init?.body ? JSON.parse(String(init.body)) as Record<string, unknown> : {});
    return new Response(JSON.stringify({ ok: true, recorded: true }), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
  return bodies;
}

function fillRequiredTrade() {
  fireEvent.change(screen.getByLabelText("日期"), { target: { value: "2026-07-17" } });
  fireEvent.change(screen.getByLabelText("代码"), { target: { value: "600519.SH" } });
  fireEvent.change(screen.getByLabelText("数量"), { target: { value: "100" } });
  fireEvent.change(screen.getByLabelText("成交价"), { target: { value: "1500.25" } });
}

function confirmSave() {
  fireEvent.click(screen.getByRole("button", { name: "保存流水" }));
  fireEvent.click(screen.getByRole("button", { name: "再点一次确认" }));
}

describe("TradeModal · TradeCreate 费税", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("fee/tax 填写时按数值携带", async () => {
    const bodies = stubTradePost();
    render(<TradeModal accountId="7" open onOpenChange={() => {}} />, { wrapper: wrapperFor(makeClient()) });
    fillRequiredTrade();
    fireEvent.change(screen.getByLabelText("手续费（可选）"), { target: { value: "3.5" } });
    fireEvent.change(screen.getByLabelText("税费（可选）"), { target: { value: "1.25" } });
    confirmSave();

    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ side: "BUY", fee: 3.5, tax: 1.25 });
  });

  it("fee/tax 未填时不携带，保留后端默认", async () => {
    const bodies = stubTradePost();
    render(<TradeModal accountId="7" open onOpenChange={() => {}} />, { wrapper: wrapperFor(makeClient()) });
    fillRequiredTrade();
    confirmSave();

    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).not.toHaveProperty("fee");
    expect(bodies[0]).not.toHaveProperty("tax");
  });
});

describe("useAddTrade · 分析缓存失效", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("成交后失效估值/风险/归因/回测/调仓等 portfolio 前缀，不波及无关域", async () => {
    stubTradePost();
    const client = makeClient();
    const affected = [
      ["portfolio", "valuation", { account_id: 7 }],
      ["portfolio", "valuation-percentile", { account_id: 7 }],
      ["portfolio", "risk-snapshot", { account_id: 7 }],
      ["portfolio", "attribution", { account_id: 7 }],
      ["portfolio", "backtest", { account_id: 7 }],
      ["portfolio", "rebalance", { account_id: 7 }],
      ["investment-accounts", "positions", { account_id: 7 }],
      ["account", "overview"],
    ] as const;
    const unaffected = ["market", "industry-fund-flow"] as const;
    affected.forEach((key) => client.setQueryData(key, { value: "A" }));
    client.setQueryData(unaffected, { value: "market" });
    const { result } = renderHook(() => useAddTrade(7), { wrapper: wrapperFor(client) });

    await act(async () => {
      await result.current.mutateAsync({
        direction: "卖出",
        ts_code: "600519.SH",
        quantity: 100,
        price: 1500,
        trade_date: "2026-07-17",
      });
    });

    affected.forEach((key) => expect(client.getQueryState(key)?.isInvalidated).toBe(true));
    expect(client.getQueryState(unaffected)?.isInvalidated).toBe(false);
  });
});
