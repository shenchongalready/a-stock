import { useState, type ReactNode } from "react";
import type { Story } from "@ladle/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { TradePlan } from "@/api/schemas/decision";
import { AdoptPlanDialog } from "./AdoptPlanDialog";
import { AdjustPlanDialog } from "./AdjustPlanDialog";
import { ConfirmExecuteDialog } from "./ConfirmExecuteDialog";

const plan: TradePlan = {
  id: 301,
  ts_code: "600519.SH",
  stock_name: "贵州茅台",
  direction: "BUY",
  status: "DRAFT",
  plan_price: -1,
  stop_loss_price: 1600,
  take_profit_price: 1850,
  position_pct: 0.08,
  filled_shares: 0,
  fill_count: 0,
  simulated_pnl: null,
  simulated_return_ratio: null,
  confidence: 0.72,
  rationale: "只用于表单本地错误态视觉；不会发出请求。",
  citations: [],
};

function StoryQuery({ children }: { children: ReactNode }) {
  const [client] = useState(() => new QueryClient({ defaultOptions: { queries: { retry: false } } }));
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

export const AdoptError: Story = () => (
  <StoryQuery>
    <AdoptPlanDialog adopt={{ ts_code: "600519.SH", source_report_id: 901 }} open onClose={() => undefined} />
  </StoryQuery>
);

export const AdjustError: Story = () => (
  <StoryQuery>
    <AdjustPlanDialog plan={plan} open onOpenChange={() => undefined} />
  </StoryQuery>
);

export const ConfirmError: Story = () => (
  <StoryQuery>
    <ConfirmExecuteDialog plan={{ ...plan, plan_price: 0 }} open onOpenChange={() => undefined} />
  </StoryQuery>
);
