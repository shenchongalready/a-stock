import { AlertTriangle } from "lucide-react";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { Num, type NumTone } from "@/components/ui/Num";
import { Badge } from "@/components/ui/Badge";
import { useFactorSnapshot } from "@/api/hooks/symbol";
import { Meter } from "@/components/ui/Meter";

/** 方向色:看多/正向 = bull(红)、看空/负向 = bear(绿);无则中性。 */
function dirTone(d?: string | null): NumTone {
  if (!d) return "none";
  if (/up|多|涨|正|positive|bull|强|高/i.test(d)) return "bull";
  if (/down|空|跌|负|negative|bear|弱|低/i.test(d)) return "bear";
  return "none";
}

/** B4 因子 tab(`.dc 2387-2401`):声明 pill(--warn 琥珀)+ score 值按 direction 变色 + confidence 条(复审:无 grade、用 score/direction/confidence)。 */
export function FactorTab({ code }: { code: string }) {
  const q = useFactorSnapshot(code);
  return (
    <DataBlock query={q} skeletonHeight={180}>
      {(s) => {
        if (s.freshness === "computing") return <EmptyState title="因子计算中" description="后端快照物化中,稍后刷新" />;
        if (s.factors.length === 0) return <EmptyState title="暂无因子数据" />;
        return (
          <div className="flex flex-col gap-sp-3">
            {/* 声明 pill(--warn 琥珀,非红涨绿跌) */}
            <div className="flex items-center gap-sp-2 rounded-chip border border-warn bg-warn-surface px-sp-3 py-sp-1 text-[11px] text-warn">
              <AlertTriangle size={12} aria-hidden />
              预测力:经济先验、经研究保留 · 非已验证有效性
              {s.freshness && s.freshness !== "fresh" ? <Badge tone="info">{s.freshness}</Badge> : null}
            </div>
            <ul className="flex flex-col gap-sp-2">
              {s.factors.slice(0, 10).map((f, i) => {
                const tone = dirTone(f.direction);
                const conf = typeof f.confidence === "number" ? Math.max(0, Math.min(1, f.confidence)) : null;
                return (
                  <li key={f.key ?? i} className="flex items-center gap-sp-3">
                    <span className="w-28 shrink-0 truncate text-xs text-secondary">{f.label ?? f.key}</span>
                    {/* confidence 条(宽=置信),色=方向 */}
                    <Meter value={conf != null ? conf * 100 : null} tone={tone === "bull" ? "bull" : tone === "bear" ? "bear" : "brand"} className="h-1.5 flex-1" aria-label="因子置信" />
                    {/* score 值(按方向变色) */}
                    <Num value={f.score ?? f.value ?? null} kind="plain" tone={tone} className="w-12 text-right text-xs" />
                    <Num value={conf != null ? conf * 100 : null} kind="pct" pctMode="percent" signed={false} digits={0} className="w-12 shrink-0 text-right text-[11px] text-meta" />
                  </li>
                );
              })}
            </ul>
            <p className="text-[11px] text-meta">等级用 score、变色用 direction、置信 confidence(条宽);后端无 grade,不伪造。IC 有效性见研究中心。</p>
          </div>
        );
      }}
    </DataBlock>
  );
}
