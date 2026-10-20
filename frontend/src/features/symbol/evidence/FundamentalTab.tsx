import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { StatCell } from "@/components/data/StatCell";
import { Num } from "@/components/ui/Num";
import { useFinancialIndicators, useFinancialTrends } from "@/api/hooks/stocks";
import type { FinancialIndicatorRow, FinancialTrendNode } from "@/api/schemas/financial";
import { yoyFromSeries } from "./yoy";
import { SecondaryEvidenceState } from "./SecondaryEvidenceState";

/**
 * 同比 sub(P2):优先**精确同比%**(yoyFromSeries 期对齐,有则显红涨绿跌 tone="auto");
 * 无同期/负基数 → null → 退**趋势方向**(trends.{key}.direction/improving,改善红/恶化绿,标注)。
 */
function YoyOrTrend({ yoy, t }: { yoy: number | null; t?: FinancialTrendNode }) {
  if (yoy != null) {
    return (
      <span className="flex items-center gap-sp-1">
        <span className="text-meta">同比</span>
        <Num value={yoy} kind="pct" pctMode="percent" tone="auto" className="text-[11px]" />
      </span>
    );
  }
  if (!t || (t.improving == null && !t.direction)) return null;
  const imp = t.improving;
  const cls = imp === true ? "text-bull-text" : imp === false ? "text-bear-text" : "text-meta";
  const arrow = imp === true ? "↑" : imp === false ? "↓" : "→";
  const label = imp === true ? "改善" : imp === false ? "恶化" : (t.direction ?? "");
  return <span className={cls}>趋势 {arrow}{label}</span>;
}

/** B3 基本面 tab(`.dc 2371-2383`):8 项 2 列网格(/financial-indicators 实测值)+ 趋势方向(微调单:trends.{key} 方向,后端无 yoy)。 */
export function FundamentalTab({ code }: { code: string }) {
  const q = useFinancialIndicators(code);
  const trends = useFinancialTrends(code);
  return (
    <DataBlock query={q} skeletonHeight={355} isEmpty={(d) => d.length === 0} empty={<EmptyState title="暂无财务数据" />}>
      {(rows) => {
        const r: FinancialIndicatorRow = [...rows].sort((a, b) => String(b.end_date).localeCompare(String(a.end_date)))[0];
        const tr = trends.data?.trends ?? {};
        const series = trends.data?.series ?? [];
        const hasTrendData = series.length > 0 || Object.values(tr).some(
          (node) => node != null && (typeof node.latest === "number" || typeof node.last === "number" || !!node.direction),
        );
        // key 用于从 series 期对齐算精确同比;无 key(如流动比率)则不算同比。
        const items: { label: string; value: number | null | undefined; pct?: boolean; trend?: FinancialTrendNode; key?: string }[] = [
          { label: "ROE", value: r.roe, pct: true, trend: tr.roe, key: "roe" },
          { label: "净利率", value: r.netprofit_margin, pct: true, trend: tr.netprofit_margin, key: "netprofit_margin" },
          { label: "毛利率", value: r.grossprofit_margin, pct: true, trend: tr.grossprofit_margin, key: "grossprofit_margin" },
          { label: "EPS", value: r.eps, trend: tr.eps, key: "eps" },
          { label: "BPS", value: r.bps, key: "bps" },
          { label: "资产负债率", value: r.debt_to_assets, pct: true, key: "debt_to_assets" },
          { label: "流动比率", value: r.current_ratio },
          { label: "速动比率", value: r.quick_ratio },
        ];
        return (
          <div className="flex flex-col gap-sp-3">
            <SecondaryEvidenceState
              label="财务趋势"
              emptyMessage="暂无财务趋势数据"
              isPending={trends.isPending}
              isError={trends.isError}
              hasUsableData={hasTrendData}
              onRetry={() => { void trends.refetch(); }}
            />
            <span className="text-[11px] text-meta">报告期 {r.end_date}</span>
            <div className="grid grid-cols-2 gap-sp-4">
              {items.map((it) => (
                <StatCell
                  key={it.label}
                  label={it.label}
                  value={<Num value={it.value ?? null} kind={it.pct ? "pct" : "plain"} pctMode={it.pct ? "percent" : undefined} className="text-base" />}
                  sub={<YoyOrTrend yoy={it.key ? yoyFromSeries(series, it.key) : null} t={it.trend} />}
                />
              ))}
            </div>
            <p className="text-[11px] text-meta">同比按同报告期对齐；无同期/负基数时仅展示后端趋势方向，副证据失败不影响财务主数据。</p>
          </div>
        );
      }}
    </DataBlock>
  );
}
