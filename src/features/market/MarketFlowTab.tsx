import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { Num } from "@/components/ui/Num";
import { SourceBadge } from "@/components/data/SourceBadge";
import { FreshnessBadge } from "@/components/data/FreshnessBadge";
import { useIndustryFundFlow } from "@/api/hooks/market";
import type { IndustryFundFlowItem } from "@/api/schemas/market";
import { Meter } from "@/components/ui/Meter";
import { IndustryFundFlowPct, IndustryFundFlowTrustBadge } from "./IndustryFundFlowTrust";

/** mkFlow(PAGESPEC §6 `.dc 1527`):行业资金净流入·今日,横条红流入/绿流出、中线分界。 */
export function MarketFlowTab() {
  const q = useIndustryFundFlow();
  return (
    <Card>
      <SectionHeader
        title="行业资金净流入 · 今日"
        meta={
          <span className="flex items-center gap-sp-2">
            <SourceBadge label="行业资金流" endpoint="/market/industry-fund-flow" />
            {q.data?.source_quality === "live" ? <FreshnessBadge at={q.data.fetched_at} /> : null}
            <IndustryFundFlowTrustBadge
              source={q.data?.source}
              quality={q.data?.source_quality}
              fetchedAt={q.data?.fetched_at}
            />
          </span>
        }
      />
      <CardBody className="flex flex-col gap-sp-2">
        {/* 批5:红流入 / 绿流出 图例(设计) */}
        <div className="flex items-center gap-sp-4 text-[11px] text-meta">
          <span className="flex items-center gap-sp-1"><span className="inline-block h-2 w-3 rounded-chip bg-bull" /> 净流入</span>
          <span className="flex items-center gap-sp-1"><span className="inline-block h-2 w-3 rounded-chip bg-bear" /> 净流出</span>
          <span className="ml-auto">中线分界 · 净额</span>
          <span className="w-20 text-right">主力净占比</span>
        </div>
        <DataBlock
          query={q}
          isEmpty={(d) => d.source_quality === "unavailable" || d.items.length === 0}
          empty={
            <EmptyState
              title={q.data?.source_quality === "unavailable" ? "行业资金流暂不可用" : "暂无行业资金数据"}
              description={q.data?.source_quality === "unavailable" ? "主源、备用源与缓存均不可用,未展示推算数据。" : undefined}
            />
          }
          errorMessage="行业资金流读取失败"
        >
          {(d) => <FlowBars items={d.items} />}
        </DataBlock>
      </CardBody>
    </Card>
  );
}

export function FlowBars({ items }: { items: IndustryFundFlowItem[] }) {
  const sorted = [...items].sort((a, b) => {
    if (a.main_net_amt == null) return b.main_net_amt == null ? 0 : 1;
    if (b.main_net_amt == null) return -1;
    return b.main_net_amt - a.main_net_amt;
  });
  const maxAbs = Math.max(1, ...sorted.flatMap((i) => (i.main_net_amt == null ? [] : [Math.abs(i.main_net_amt)])));
  return (
    <ul className="flex max-h-[560px] flex-col gap-sp-2 overflow-y-auto pr-sp-1">
      {sorted.map((it, i) => {
        const v = it.main_net_amt;
        const pct = v == null ? null : (Math.abs(v) / maxAbs) * 50;
        return (
          <li key={it.code ?? it.name ?? i} className="flex items-center gap-sp-3 text-xs">
            <span className="w-24 shrink-0 truncate text-secondary" title={it.name}>
              {it.name}
            </span>
            {/* 净额缺失时整条方向轴不画；真 0 保留中线轨并显示 0。 */}
            {v == null || pct == null ? (
              <span className="h-4 flex-1" aria-label={`${it.name ?? "未知板块"}净额缺失`} />
            ) : (
              <Meter
                kind="diverging"
                value={(v >= 0 ? 1 : -1) * pct}
                className="h-4 flex-1"
                aria-label={`${it.name ?? "未知板块"}板块净流`}
              />
            )}
            {/* 净额为主轴;main_net_amt/main_net_pct 为 null 均显示 —，严禁补 0/自算。 */}
            <Num value={v} kind="large" tone="auto" className="w-24 shrink-0 text-right" />
            <IndustryFundFlowPct value={it.main_net_pct} className="w-20 shrink-0 text-right" />
          </li>
        );
      })}
    </ul>
  );
}
