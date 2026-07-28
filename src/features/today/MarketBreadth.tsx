import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState, PartialBanner } from "@/components/ui/DataBlock";
import { SourceBadge } from "@/components/data/SourceBadge";
import { StatCell } from "@/components/data/StatCell";
import { Num } from "@/components/ui/Num";
import { useMarketBreadth } from "@/api/hooks/market";
import { Meter } from "@/components/ui/Meter";
import type { MarketBreadth as MarketBreadthData } from "@/api/schemas/market";

/**
 * 市场宽度(PAGESPEC §1 `.dc 323`,批3 C):接 /analytics/market/breadth。
 * 涨=红(bull)、跌=绿(bear);上涨占比派生 advancing/total;无源诚实降级、不伪造。
 */
export function MarketBreadth() {
  const q = useMarketBreadth();
  return (
    <Card>
      <SectionHeader
        title="市场宽度"
        meta={
          <span className="flex flex-wrap items-center justify-end gap-sp-2">
            <SourceBadge label="涨跌家数" endpoint="/analytics/market/breadth" />
            {q.data?.trade_date ? <span className="num text-xs text-meta">交易日 {q.data.trade_date}</span> : null}
          </span>
        }
      />
      <CardBody>
        <DataBlock
          query={q} skeletonHeight={135}
          isEmpty={(d) =>
            !d.trade_date &&
            (d.total ?? 0) === 0 &&
            (d.advancing ?? 0) === 0 &&
            (d.declining ?? 0) === 0 &&
            (d.unchanged ?? 0) === 0
          }
          empty={<EmptyState title="暂无市场宽度" />}
          errorMessage="市场宽度读取失败"
        >
          {(d) => <MarketBreadthContent data={d} />}
        </DataBlock>
      </CardBody>
    </Card>
  );
}

/** 覆盖态只约束涨跌停；涨/跌/平与总家数始终按自身完整口径展示。 */
export function MarketBreadthContent({ data }: { data: MarketBreadthData }) {
  const adv = data.advancing ?? 0;
  const dec = data.declining ?? 0;
  const unch = data.unchanged ?? 0;
  const total = data.total ?? adv + dec + unch;
  const advPct = total > 0 ? (adv / total) * 100 : null;
  const limitMissing = data.limit_data_status === "missing";
  const coverageNote =
    data.limit_data_status === "partial"
      ? `涨跌停覆盖 ${data.limit_rows}/${total}，统计不完整`
      : limitMissing
        ? "涨跌停覆盖缺失，涨停/跌停暂不可用"
        : null;

  return (
    <div className="flex flex-col gap-sp-3">
      {coverageNote ? <PartialBanner note={coverageNote} /> : null}
      {total > 0 ? (
        <div className="flex flex-col gap-sp-1">
          <div className="flex justify-between text-xs">
            <span className="text-bull-text">上涨 {adv}</span>
            <span className="text-meta">平 {unch}</span>
            <span className="text-bear-text">下跌 {dec}</span>
          </div>
          <Meter
            kind="segments"
            segments={[
              { value: (adv / total) * 100, tone: "bull" },
              { value: (unch / total) * 100, tone: "neutral" },
              { value: (dec / total) * 100, tone: "bear" },
            ]}
            aria-label="涨跌平分布"
          />
          <span className="text-[11px] text-meta">上涨占比 <Num value={advPct} kind="pct" pctMode="percent" tone="auto" /></span>
        </div>
      ) : null}
      <div className="grid grid-cols-3 gap-sp-3">
        <StatCell label="涨停" value={<Num value={limitMissing ? null : data.limit_up ?? null} kind="int" tone="bull" sig />} />
        <StatCell label="跌停" value={<Num value={limitMissing ? null : data.limit_down ?? null} kind="int" tone="bear" sig />} />
        <StatCell label="总家数" value={<Num value={total} kind="int" />} />
      </div>
    </div>
  );
}
