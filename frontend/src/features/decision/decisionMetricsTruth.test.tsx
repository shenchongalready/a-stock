import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { useDecisionJournal } from "@/api/hooks/decision";
import { decisionJournalSummarySchema } from "@/api/schemas/decision";
import { DecisionJournal } from "./DecisionJournal";
import { DecisionSummary } from "./DecisionSummary";

function json(data: unknown) {
  return new Response(JSON.stringify(data), { status: 200, headers: { "Content-Type": "application/json" } });
}

function renderMetrics(summary: Record<string, unknown>) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const path = new URL(String(input instanceof Request ? input.url : input)).pathname;
    if (path.endsWith("/decision-journal")) return json({ summary, by_symbol: [], recent: [{ id: 1, status: "FILLED", realized_pnl: 0 }] });
    if (path.endsWith("/trade-plans")) return json({ rows: [], total: 1, limit: 50, offset: 0 });
    if (path.endsWith("/alert-rules")) return json({ rows: [], total: 0, limit: 50, offset: 0, price_basis: "INTRADAY_1M" });
    throw new Error(`unexpected request:${path}`);
  }));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<MemoryRouter><QueryClientProvider client={client}><DecisionSummary /><DecisionJournal /></QueryClientProvider></MemoryRouter>);
}

function FilterProbe() {
  const query = useDecisionJournal({ ts_code: "600519.SH", start_date: "2026-01-01", end_date: "2026-06-30" });
  return <output>{query.isSuccess ? "done" : "pending"}</output>;
}

describe("K-32 决策日志 FILLED 总额", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("两个 UI 面主显后端总额并同时保留均值，不从 recent 或乘法反推", async () => {
    const view = renderMetrics({ total_plans: 9, filled_plans: 4, total_realized_pnl: 321.25, avg_realized_pnl: 120.5 });
    await waitFor(() => expect(view.container.textContent).toContain("321.25"));
    expect(screen.getAllByText("已实现盈亏总额")).toHaveLength(2);
    expect(view.container.textContent).toContain("均值 120.50");
    expect(view.container.textContent).toContain("平均已实现盈亏");
    expect(view.container.textContent).not.toContain("482.00");
    expect(view.container.textContent).toContain("仅 已成交");
    expect(view.container.querySelectorAll(".shadow-elev-focus")).toHaveLength(1);
    expect(view.container.querySelectorAll('[class~="bg-dark"]')).toHaveLength(1);
  });

  it.each([[0, "0.00"], [null, "—"]] as const)("total=%s 诚实显示 %s", async (total, expected) => {
    const view = renderMetrics({ total_plans: 2, filled_plans: 2, total_realized_pnl: total, avg_realized_pnl: 0 });
    await waitFor(() => expect(screen.getAllByText("已实现盈亏总额")).toHaveLength(2));
    for (const label of screen.getAllByText("已实现盈亏总额")) expect(label.parentElement?.textContent).toContain(expected);
    expect(view.container.textContent).toContain("均值 0.00");
  });

  it.each(["321.25", true, Number.NaN, Number.POSITIVE_INFINITY])("strict schema 拒绝 total=%s", (value) => {
    expect(decisionJournalSummarySchema.safeParse({ total_realized_pnl: value }).success).toBe(false);
  });

  it("过滤参数原样进入现有单次 GET", async () => {
    const urls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      urls.push(String(input instanceof Request ? input.url : input));
      return json({ summary: { total_realized_pnl: null }, by_symbol: [], recent: [] });
    }));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><FilterProbe /></QueryClientProvider>);
    await waitFor(() => expect(screen.getByText("done")).toBeInTheDocument());
    expect(urls).toHaveLength(1);
    const params = new URL(urls[0]!).searchParams;
    expect(Object.fromEntries(params)).toEqual({ ts_code: "600519.SH", start_date: "2026-01-01", end_date: "2026-06-30" });
  });
});
