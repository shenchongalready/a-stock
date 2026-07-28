import { useNavigate } from "react-router-dom";
import { cn } from "@/lib/cn";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { SourceBadge } from "@/components/data/SourceBadge";
import { Num } from "@/components/ui/Num";
import { useIndustryFundFlow } from "@/api/hooks/market";
import { IndustryFundFlowTrustBadge } from "@/features/market/IndustryFundFlowTrust";

/** 板块热力(PAGESPEC §1 `.dc 239`,申万一级涨跌幅;数据源行业资金流代理)。 */
export function SectorHeatmap() {
  const navigate = useNavigate();
  const q = useIndustryFundFlow();
  return (
    <Card>
      <SectionHeader
        title="板块热力"
        meta={
          <>
            <SourceBadge label="申万一级涨跌幅" endpoint="/market/industry-fund-flow" />
            <IndustryFundFlowTrustBadge
              source={q.data?.source}
              quality={q.data?.source_quality}
              fetchedAt={q.data?.fetched_at}
            />
          </>
        }
      />
      <CardBody>
        <DataBlock
          query={q} skeletonHeight={120}
          isEmpty={(d) => d.source_quality === "unavailable" || d.items.length === 0}
          empty={
            <EmptyState
              title={q.data?.source_quality === "unavailable" ? "板块资金流暂不可用" : "暂无板块数据"}
              description={q.data?.source_quality === "unavailable" ? "主源与备用源当前均不可用,未展示推算数据。" : undefined}
            />
          }
        >
          {(d) => {
            const shown = d.items.slice(0, 12);
            // D:热力用 pct_chg(申万一级涨跌幅);整列 pct_chg 皆空 → 降级为资金视图(main_net_amt),标注不伪造。
            const pctMissing = shown.every((s) => s.pct_chg == null);
            return (
              <div className="flex flex-col gap-sp-2">
                {pctMissing ? <p className="text-[11px] text-meta">涨跌幅源降级 → 显主力净额(资金视图),不伪造涨跌幅。</p> : null}
                <div className="grid grid-cols-3 gap-sp-2 md:grid-cols-6">
                  {shown.map((s) => {
                    const pct = s.pct_chg ?? null;
                    // 降级:该格无涨跌幅 → 用 main_net_amt 上色(红流入/绿流出)。
                    const heat = pct ?? s.main_net_amt ?? null;
                    const bg = heat == null || heat === 0 ? "bg-sunken" : heat > 0 ? "bg-bull-surface" : "bg-bear-surface";
                    return (
                      <button
                        key={s.name}
                        type="button"
                        onClick={() => navigate("/market")}
                        className={cn("flex flex-col gap-sp-1 rounded-btn p-sp-3 text-left", bg)}
                      >
                        <span className="truncate text-xs font-semibold text-primary">{s.name}</span>
                        {pct != null ? (
                          <Num value={pct} kind="pct" pctMode="percent" tone="auto" className="text-[15px] font-semibold" />
                        ) : (
                          <Num value={s.main_net_amt ?? null} kind="large" tone="auto" className="text-[13px] font-semibold" />
                        )}
                        {s.leader_name ? <span className="truncate text-[10px] text-meta">领涨 {s.leader_name}</span> : null}
                      </button>
                    );
                  })}
                </div>
              </div>
            );
          }}
        </DataBlock>
      </CardBody>
    </Card>
  );
}
