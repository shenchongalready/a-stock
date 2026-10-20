import { Tabs } from "@/components/ui/Tabs";
import { Card, CardBody } from "@/components/data/Card";
import { Dot } from "@/components/ui/Badge";
import { MarketRankTab } from "@/features/market/MarketRankTab";
import { MarketFlowTab } from "@/features/market/MarketFlowTab";
import { MarketNewsTab } from "@/features/market/MarketNewsTab";
import { MarketEventsTab } from "@/features/market/MarketEventsTab";
import { useMarketClock } from "@/lib/marketClock";
import { SESSION_META, type MarketSessionState } from "@/lib/session";

export function MarketFocus({ session }: { session: MarketSessionState }) {
  const meta = SESSION_META[session];
  return (
    <Card tone="dark" elev={2} className="shadow-elev-focus">
      <CardBody className="flex items-end justify-between gap-sp-4">
        <h1 className="text-lg font-semibold text-on-dark">市场</h1>
        <div className="flex items-center gap-sp-2 text-xs text-on-dark-2">
          <Dot tone={meta.live ? "live" : "neutral"} pulse={meta.live} />
          <span>市场状态 · {meta.label}</span>
        </div>
      </CardBody>
    </Card>
  );
}

/** 市场 `/market`(PAGESPEC §6 `.dc 1465–1643`):mkTabs 4 tab 收口榜单/资金/资讯/事件链。页面只组合 features/market。 */
export default function MarketPage() {
  const { session } = useMarketClock();
  return (
    <div className="flex flex-col gap-sp-3">
      <MarketFocus session={session} />
      <Tabs
        items={[
          { value: "rank", label: "行情榜单", content: <MarketRankTab /> },
          { value: "flow", label: "资金流", content: <MarketFlowTab /> },
          { value: "news", label: "资讯 7×24", content: <MarketNewsTab /> },
          { value: "events", label: "事件链", content: <MarketEventsTab /> },
        ]}
      />
    </div>
  );
}
