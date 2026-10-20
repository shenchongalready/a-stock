import { useState } from "react";
import type { Story } from "@ladle/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import type { AlertRulePage } from "@/api/schemas/decision";
import { DecisionAlerts } from "./DecisionAlerts";
import { DecisionSummary } from "./DecisionSummary";

const alertPage: AlertRulePage = {
  rows: [
    {
      id: 51,
      ts_code: "600519.SH",
      stock_name: "分页锚点 · 第 51 条",
      rule_type: "PRICE_REACH_BUY",
      comparator: "LTE",
      threshold_value: 1685,
      status: "TRIGGERED",
      cooldown_seconds: 3600,
      last_eval_price: 1682.2,
      last_distance: -0.0017,
      last_distance_unit: "relative_ratio",
      last_distance_pct: -0.0017,
      evaluation_status: "WIRED",
    },
  ],
  total: 51,
  limit: 50,
  offset: 50,
  price_basis: "INTRADAY_1M",
};

/** FE-AUDIT-009A:全局摘要 + 第二页真范围/总量/本页触发，覆盖 390/1280 响应式。 */
export const PaginationAndSummary: Story = () => {
  const [client] = useState(() => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    queryClient.setQueryData(["alert-rules", { limit: 50, offset: 50 }], alertPage);
    queryClient.setQueryData(["trade-plans", { limit: 50, offset: 0 }], { rows: [], total: 73, limit: 50, offset: 0 });
    queryClient.setQueryData(["decision-journal", null], {
      summary: { total_plans: 9, filled_plans: 4, avg_realized_pnl: 120.5, total_realized_pnl: 321.25 },
      by_symbol: [],
      recent: [],
    });
    return queryClient;
  });
  return (
    <MemoryRouter initialEntries={["/decision?alert_page=2#sec-alerts"]}>
      <QueryClientProvider client={client}>
        <div className="mx-auto flex max-w-6xl flex-col gap-sp-3 bg-page p-sp-3">
          <DecisionSummary />
          <DecisionAlerts />
        </div>
      </QueryClientProvider>
    </MemoryRouter>
  );
};
