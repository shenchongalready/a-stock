import { describe, it, expect, vi, afterEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { DecisionSummary } from "./DecisionSummary";

/**
 * FE-F3 决策摘要两处诚实化:
 * K-32 只消费后端 FILLED 总额，保留均值，不做 avg×filled_plans 或 recent 反推；
 * P1-05 「预警触发」按 status=TRIGGERED 精确统计(evaluation_status 是能力接入态,不携带触发信息)。
 */
function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <MemoryRouter><QueryClientProvider client={qc}>{children}</QueryClientProvider></MemoryRouter>;
}

function stubFetch() {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input instanceof Request ? input.url : input);
      let body: unknown = {};
      if (url.includes("/decision-journal")) {
        body = { summary: { total_plans: 9, filled_plans: 4, avg_realized_pnl: 120.5, total_realized_pnl: 321.25 }, by_symbol: [], recent: [] };
      } else if (url.includes("/alert-rules")) {
        body = {
          rows: [
            { id: 1, ts_code: "600519.SH", status: "TRIGGERED", evaluation_status: "WIRED", last_distance: 0, last_distance_unit: "relative_ratio" },
            { id: 2, ts_code: "601012.SH", status: "ACTIVE", evaluation_status: "WIRED", last_distance: 0, last_distance_unit: "relative_ratio" },
            { id: 3, ts_code: "300750.SZ", status: "ACTIVE", evaluation_status: "MODELED_NOT_WIRED", last_distance: 0, last_distance_unit: "relative_ratio" },
          ],
          total: 61,
          limit: 50,
          offset: 0,
          price_basis: "INTRADAY_1M",
        };
      } else if (url.includes("/trade-plans")) {
        body = { rows: [], total: 73, limit: 50, offset: 0 };
      }
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }),
  );
}

describe("DecisionSummary · K-32 FILLED 总额 + P1-05 触发真源", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("主显真总额并保留均值，不用 avg×filled 反推；触发只认 status=TRIGGERED", async () => {
    stubFetch();
    const { container } = render(<DecisionSummary />, { wrapper });

    await waitFor(() => expect(container.textContent).toContain("321.25"));
    expect(screen.getByText("已实现盈亏总额")).toBeInTheDocument();
    expect(container.textContent).toContain("仅 已成交(4 笔) · 均值 120.50");
    expect(container.textContent).not.toContain("482");
    expect(container.querySelectorAll(".shadow-elev-focus")).toHaveLength(1);

    const planCell = screen.getByText("决策卡").parentElement!;
    await waitFor(() => expect(planCell.textContent).toContain("73")); // 计数取 envelope.total，不取当前页 rows.length

    const alertCell = screen.getByText("预警规则").parentElement!;
    await waitFor(() => expect(alertCell.textContent).toContain("61"));
    expect(alertCell.textContent).toContain("本页触发 1 条");
    expect(alertCell.textContent).not.toContain("本页触发 3 条"); // 不把全部规则/接入态当触发
  });
});
