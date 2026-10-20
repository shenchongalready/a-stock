import { useState } from "react";
import type { Story } from "@ladle/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { attributionFixture } from "@/api/msw/portfolio-fixtures";
import type { Attribution } from "@/api/schemas/portfolio";
import { PortfolioAttribution } from "./PortfolioAttribution";

const states: Array<{ label: string; accountId: string; data: Attribution }> = [
  { label: "可用 · 默认 trailing 12 月", accountId: "story-ok", data: attributionFixture },
  {
    label: "不可用 · 原因可见",
    accountId: "story-empty",
    data: { available: false, window: null, factors: [], total_excess: null, specific_return: null, residual: null, note: "缺少可归因持仓样本。" },
  },
  {
    label: "坏响应 · 诚实空回退",
    accountId: "story-bad",
    data: { available: false, window: null, factors: [], total_excess: null, specific_return: null, residual: null, note: "归因响应格式异常，未展示不可信数据。" },
  },
  {
    label: "部分期间 · note 说明",
    accountId: "story-partial",
    data: { ...attributionFixture, specific_return: null, note: "部分月份缺少冻结 specific_returns；当前结果仅覆盖可用期间。" },
  },
];

function AttributionState({ label, accountId, data }: (typeof states)[number]) {
  const [client] = useState(() => {
    const next = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    next.setQueryData(["portfolio", "attribution", { account_id: accountId }], data);
    return next;
  });
  return (
    <section className="flex flex-col gap-sp-2">
      <h2 className="text-sm font-semibold text-primary">{label}</h2>
      <QueryClientProvider client={client}><PortfolioAttribution accountId={accountId} /></QueryClientProvider>
    </section>
  );
}

/** FE-BACKLOG-020A:可用/不可用/坏响应回退/部分期间 note 的 390px 与 1280px 真值基线。 */
export const States: Story = () => (
  <div className="mx-auto flex max-w-6xl flex-col gap-sp-6 bg-page p-sp-3">
    {states.map((state) => <AttributionState key={state.accountId} {...state} />)}
  </div>
);
