import { EmptyState } from "@/components/ui/DataBlock";
import type { IndustryFundFlowSource, IndustryFundFlowSourceQuality } from "@/api/schemas/market";
import { IndustryFundFlowPct, IndustryFundFlowTrustBadge } from "./IndustryFundFlowTrust";

const states: Array<{
  label: string;
  source: IndustryFundFlowSource;
  quality: IndustryFundFlowSourceQuality;
  fetchedAt?: string;
}> = [
  { label: "主源", source: "eastmoney_push2", quality: "live" },
  { label: "备用源", source: "ths_hyzjl", quality: "degraded_semantics" },
  { label: "缓存", source: "eastmoney_push2", quality: "stale_cache", fetchedAt: "2026-07-10T10:00:00+08:00" },
];

/** FE-CONSUME-048:四态来源可信层 + 备胎 main_net_pct=null 的「—」视觉基线。 */
export const SourceQualityStates = () => (
  <div className="flex w-[520px] flex-col gap-sp-4 rounded-card border border-line bg-card p-sp-4">
    <div className="flex flex-col gap-sp-2">
      {states.map((state) => (
        <div key={state.quality} className="flex items-center justify-between rounded-btn bg-sunken px-sp-3 py-sp-2">
          <span className="text-xs text-secondary">{state.label}</span>
          <IndustryFundFlowTrustBadge source={state.source} quality={state.quality} fetchedAt={state.fetchedAt} />
        </div>
      ))}
    </div>
    <div className="flex items-center justify-between rounded-btn bg-sunken px-sp-3 py-sp-2">
      <span className="text-xs text-secondary">备用源 · 主力净占比</span>
      <IndustryFundFlowPct value={null} className="text-right" />
    </div>
    <div className="rounded-btn border border-hairline">
      <EmptyState title="行业资金流暂不可用" description="主源、备用源与缓存均不可用,未展示推算数据。" />
    </div>
  </div>
);
