import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { FreshnessBadge } from "@/components/data/FreshnessBadge";
import {
  eventChainsFixture,
  industryFundFlowAmountFixture,
  marketBreadthCoverageFixtures,
} from "@/api/msw/market-fixtures";
import { MarketBreadthContent } from "@/features/today/MarketBreadth";
import { FlowBars } from "./MarketFlowTab";
import { MarketEventsContent } from "./MarketEventsTab";

const storyQueryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });

export const BreadthCoverageStates = () => (
  <div className="grid w-[1080px] grid-cols-3 gap-sp-3 bg-page p-sp-4">
    {Object.entries(marketBreadthCoverageFixtures).map(([state, data]) => (
      <Card key={state}>
        <SectionHeader title={`市场宽度 · ${state}`} meta={<span className="num text-xs text-meta">交易日 {data.trade_date}</span>} />
        <CardBody><MarketBreadthContent data={data} /></CardBody>
      </Card>
    ))}
  </div>
);

export const MarketEnvelopeStates = () => (
  <QueryClientProvider client={storyQueryClient}>
    <MemoryRouter>
      <div className="flex w-[760px] flex-col gap-sp-3 bg-page p-sp-4">
        <Card>
          <SectionHeader title="热度榜" meta={<FreshnessBadge at="2026-07-10T10:00:00+08:00" />} />
          <CardBody className="flex items-center justify-between text-sm text-secondary">
            <span>items 保留当前页</span><span>fetched_at 新鲜度</span>
          </CardBody>
        </Card>
        <Card>
          <SectionHeader title="概念扩散" meta={<FreshnessBadge at="2026-07-10T10:00:00+08:00" />} />
          <CardBody className="text-sm text-secondary">榜单行与响应抓取时点同屏</CardBody>
        </Card>
        <div className="flex items-center gap-sp-2 text-xs text-meta">
          <span>事件链 · 响应生成</span><FreshnessBadge at="2026-07-10T10:30:00+08:00" />
        </div>
        <MarketEventsContent page={eventChainsFixture} />
      </div>
    </MemoryRouter>
  </QueryClientProvider>
);

export const FundFlowAmountStates = () => (
  <div className="w-[720px] bg-page p-sp-4">
    <Card>
      <SectionHeader title="行业资金净额 · 空值与真零" />
      <CardBody><FlowBars items={industryFundFlowAmountFixture} /></CardBody>
    </Card>
  </div>
);
