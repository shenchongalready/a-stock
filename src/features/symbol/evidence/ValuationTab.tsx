import { DataBlock } from "@/components/ui/DataBlock";
import { Num } from "@/components/ui/Num";
import { Badge } from "@/components/ui/Badge";
import { useValuationVerdict, useValuationPercentile } from "@/api/hooks/symbol";
import { useQuote } from "@/api/quote-center";
import { pctileTone, valuationBadgeTone } from "@/lib/valuationTone";
import { Meter } from "@/components/ui/Meter";
import { SecondaryEvidenceState } from "./SecondaryEvidenceState";

type Row = { label: string; value: number | null; pctMode?: boolean; percentile: number | null };

/** 分位条行:k / v / bar；缺分位只显破折号，整体真空/故障由副证据状态统一说明。 */
function PercentileRow({ r }: { r: Row }) {
  const p = r.percentile;
  const tone = pctileTone(p);
  return (
    <div className="flex items-center gap-sp-3 border-b border-hairline py-sp-2 last:border-0">
      <span className="w-20 shrink-0 text-xs text-meta">{r.label}</span>
      {/* §2.3 估值色红线:分位高低走状态语义(warn/info/中性),零涨跌色。 */}
      <Num value={r.value} kind={r.pctMode ? "pct" : "plain"} pctMode={r.pctMode ? "percent" : undefined} tone={pctileTone(p)} className="w-16 text-right text-sm" />
      <Meter value={typeof p === "number" ? p : null} tone={tone === "none" ? "neutral" : tone} className="h-1.5 flex-1" aria-label="估值分位" />
      <span className="w-24 shrink-0 text-right text-[11px] text-meta">{typeof p === "number" ? <>分位 <Num value={Math.round(p)} kind="int" className="text-[11px]" /></> : "—"}</span>
    </div>
  );
}

/** B2 估值 tab(`.dc 2356-2367`):近3年分位条。值 ← valuation-verdict/quote,分位 ← /valuation-percentile(复审接真端点)。 */
export function ValuationTab({ code }: { code: string }) {
  const q = useValuationVerdict(code);
  const pct = useValuationPercentile(code);
  const quote = useQuote(code);
  return (
    <DataBlock query={q} skeletonHeight={290}>
      {(v) => {
        // 微调单:percentiles 是嵌套对象,分位取 .{pe_ttm,pb,dv_ttm}.percentile(非扁平)。
        const pp = pct.data?.percentiles;
        const hasPercentileData = [pp?.pe_ttm, pp?.pb, pp?.ps_ttm, pp?.dv_ttm].some(
          (node) => node != null && (typeof node.current === "number" || typeof node.percentile === "number"),
        );
        const rows: Row[] = [
          { label: "PE-TTM", value: pp?.pe_ttm?.current ?? v.pe_ttm ?? quote?.pe_ttm ?? null, percentile: pp?.pe_ttm?.percentile ?? null },
          { label: "PB", value: pp?.pb?.current ?? quote?.pb ?? null, percentile: pp?.pb?.percentile ?? null },
          { label: "PEG", value: v.peg ?? null, percentile: null },
          { label: "股息率", value: pp?.dv_ttm?.current ?? null, pctMode: true, percentile: pp?.dv_ttm?.percentile ?? null },
          { label: "PE 锚", value: v.pe_anchor ?? null, percentile: null },
        ];
        return (
          <div className="flex flex-col gap-sp-3">
            <SecondaryEvidenceState
              label="估值分位"
              emptyMessage="暂无估值分位数据"
              isPending={pct.isPending}
              isError={pct.isError}
              hasUsableData={hasPercentileData}
              onRetry={() => { void pct.refetch(); }}
            />
            <div className="flex flex-wrap items-center gap-sp-3">
              {/* §2.3 估值色红线:verdict 状态语义徽标、锚偏离中性——估值面零涨跌色。 */}
              {v.verdict ? <Badge tone={valuationBadgeTone(v.verdict)}>{v.verdict}</Badge> : null}
              {v.anchor_deviation_pct != null ? (
                <span className="text-xs text-meta">锚偏离 <Num value={v.anchor_deviation_pct} kind="pct" pctMode="percent" /></span>
              ) : null}
              {v.years_to_anchor != null ? <span className="text-xs text-meta">回归 {Math.round(v.years_to_anchor)} 年</span> : null}
              {pct.data?.window_days ? <span className="text-xs text-meta">近 {Math.round(pct.data.window_days)} 日分位</span> : null}
            </div>
            <div className="flex flex-col">
              {rows.map((r) => (
                <PercentileRow key={r.label} r={r} />
              ))}
            </div>
            {v.reason.length > 0 ? (
              <ul className="list-disc pl-sp-5 text-xs text-secondary">
                {v.reason.map((r, i) => (
                  <li key={i}>{r}</li>
                ))}
              </ul>
            ) : null}
            <p className="text-[11px] text-meta">分位取自近三年估值分布；副证据缺失或失败不影响上方估值主证据。</p>
          </div>
        );
      }}
    </DataBlock>
  );
}
