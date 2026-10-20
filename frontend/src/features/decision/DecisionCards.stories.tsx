import { useState } from "react";
import type { Story } from "@ladle/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { QuoteProvider } from "@/api/quote-center";
import type { TradePlan, TradePlanPage, TradePlanStatus } from "@/api/schemas/decision";
import { DecisionCards } from "./DecisionCards";
import { DecisionCard } from "./DecisionCard";

const page: TradePlanPage = {
  rows: [
    { id: 51, ts_code: null, stock_name: "分页锚点 · 第 51 条", direction: "BUY", status: "DRAFT", plan_price: 1680, take_profit_price: 1850, stop_loss_price: 1600, position_pct: 0.08, filled_shares: 0, fill_count: 0, simulated_pnl: null, simulated_return_ratio: null, confidence: 0.72, rationale: "第二页只渲当前数据；筛选和页码可复制、可刷新恢复。", citations: [], source_report_id: 901 },
    { id: 52, ts_code: null, stock_name: "分页锚点 · 第 52 条", direction: "ADD", status: "DRAFT", plan_price: 192, take_profit_price: 225, stop_loss_price: 176, position_pct: 0.06, filled_shares: 0, fill_count: 0, simulated_pnl: null, simulated_return_ratio: null, confidence: 0.66, rationale: "总量来自 envelope.total，不用当前页 rows.length 冒充。", citations: [], source_report_id: 902 },
    { id: 53, ts_code: null, stock_name: "分页锚点 · 第 53 条", direction: "REDUCE", status: "DRAFT", plan_price: 88, take_profit_price: 82, stop_loss_price: 94, position_pct: 0.04, filled_shares: 0, fill_count: 0, simulated_pnl: null, simulated_return_ratio: null, confidence: 0.58, rationale: "每页上限 50；翻页时旧请求会被取消。", citations: [], source_report_id: 903 },
  ],
  total: 53,
  limit: 50,
  offset: 50,
};

/** FE-AUDIT-008A:第二页范围/总量、状态筛选与翻页动作的响应式基线。 */
export const PaginationAndFilter: Story = () => {
  const [client] = useState(() => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    queryClient.setQueryData(["trade-plans", { status: "DRAFT", limit: 50, offset: 50 }], page);
    return queryClient;
  });
  return (
    <MemoryRouter initialEntries={["/decision?plan_status=DRAFT&plan_page=2"]}>
      <QueryClientProvider client={client}>
        <QuoteProvider>
          <div className="mx-auto max-w-6xl">
            <DecisionCards />
          </div>
        </QuoteProvider>
      </QueryClientProvider>
    </MemoryRouter>
  );
};

const statusLabels: Record<TradePlanStatus, string> = {
  DRAFT: "草稿 · 可模拟确认/调整",
  ACTIVE: "生效 · 可调整/关联成交",
  QUEUED: "部分成交 · 可调整/继续回填",
  FILLED: "累计完成 · 只读",
  EXPIRED: "已过期 · 只读",
  ABANDONED: "已放弃 · 只读",
};
const statusPlans = (Object.keys(statusLabels) as TradePlanStatus[]).map((status, index): TradePlan => ({
  id: 100 + index,
  ts_code: null,
  stock_name: statusLabels[status],
  direction: index % 2 === 0 ? "BUY" : "SELL",
  status,
  plan_price: 100 + index * 8,
  take_profit_price: 112 + index * 8,
  stop_loss_price: 94 + index * 8,
  position_pct: 0.05,
  filled_shares: status === "QUEUED" ? 40 : status === "FILLED" ? 100 : 0,
  fill_count: status === "QUEUED" ? 1 : status === "FILLED" ? 2 : 0,
  simulated_pnl: null,
  simulated_return_ratio: null,
  confidence: 0.72,
  rationale: "动作入口严格服从服务端 canonical 状态；未知状态在 schema 边界进入错误态。",
  citations: [],
}));

/** FE-AUDIT-015A:六态动作矩阵；390/1280 均不得出现终态写入口或误导 FILLED 文案。 */
export const StateCapabilities: Story = () => {
  const [client] = useState(() => new QueryClient({ defaultOptions: { queries: { retry: false } } }));
  return (
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <QuoteProvider>
          <div className="mx-auto grid max-w-6xl grid-cols-1 gap-sp-3 p-sp-3 md:grid-cols-2 xl:grid-cols-3">
            {statusPlans.map((plan) => <DecisionCard key={String(plan.id)} plan={plan} />)}
          </div>
        </QuoteProvider>
      </QueryClientProvider>
    </MemoryRouter>
  );
};
