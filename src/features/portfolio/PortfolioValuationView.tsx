import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { SourceBadge } from "@/components/data/SourceBadge";
import { StatCell } from "@/components/data/StatCell";
import { Badge } from "@/components/ui/Badge";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { Meter } from "@/components/ui/Meter";
import { Num } from "@/components/ui/Num";
import type { useIndustryExposure, usePortfolioValuationPercentile } from "@/api/hooks/portfolio";
import type { PortfolioValuation } from "@/api/schemas/portfolio";
import { valuationBadgeTone } from "@/lib/valuationTone";

type PercentileQuery = ReturnType<typeof usePortfolioValuationPercentile>;
type ExposureQuery = ReturnType<typeof useIndustryExposure>;
const PERCENTILES: { key: "pe_ttm" | "pb" | "ps_ttm" | "dv_ttm"; label: string }[] = [
  { key: "pe_ttm", label: "PE 分位" }, { key: "pb", label: "PB 分位" },
  { key: "ps_ttm", label: "PS 分位" }, { key: "dv_ttm", label: "股息率分位" },
];

function median(values: number[]): number | null {
  if (!values.length) return null;
  const sorted = [...values].sort((left, right) => left - right);
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
}

function pick(rows: { [key: string]: unknown }[], key: string) {
  return rows.map((row) => row[key]).filter((value): value is number => typeof value === "number");
}

function CoverageText({ coverage }: { coverage: number | { covered?: number | null; total?: number | null } | null | undefined }) {
  if (coverage == null) return null;
  const body = typeof coverage === "number" ? <>基于 <Num value={coverage * 100} kind="pct" pctMode="percent" signed={false} className="text-[11px]" /> 市值覆盖</>
    : coverage.covered != null && coverage.total != null ? <>基于 <Num value={coverage.covered} kind="int" className="text-[11px]" />/<Num value={coverage.total} kind="int" className="text-[11px]" /> 覆盖</> : null;
  return body ? <p className="mt-sp-2 text-[11px] text-meta">Σ权重×个股分位 · {body}(缺数据股剔除重归一)。</p> : null;
}

export function PortfolioValuationSummary({ data, percentile }: { data: PortfolioValuation; percentile: PercentileQuery }) {
  const counts = data.summary.verdict_counts ?? {};
  return <>
    <Card>
      <CardBody className="grid grid-cols-2 gap-sp-4 sm:grid-cols-4">
        <StatCell label="中位 PE-TTM" value={<Num value={median(pick(data.details, "pe_ttm"))} kind="plain" />} />
        <StatCell label="中位 PB" value={<Num value={median(pick(data.details, "pb"))} kind="plain" />} />
        <StatCell label="中位 PEG" value={<Num value={median(pick(data.details, "peg"))} kind="plain" />} />
        <StatCell label="样本数" value={<Num value={data.details.length} kind="int" />} />
      </CardBody>
      <CardBody className="pt-0 text-[11px] text-meta">组合层为持仓个股估值的中位聚合(非加权);加权估值分位见下方(FE-HANDOFF-036 #3)。</CardBody>
    </Card>
    <Card>
      <SectionHeader title="组合估值分位" meta={<SourceBadge label="估值分位" endpoint="/analytics/portfolio/valuation-percentile" />} />
      <CardBody><DataBlock query={percentile} isEmpty={(value) => !value.portfolio_percentiles || Object.values(value.portfolio_percentiles).every((entry) => entry == null)} empty={<EmptyState title="暂无估值分位" description="持仓个股分位数据不足。" />} errorMessage="估值分位读取失败">
        {(value) => <><div className="grid grid-cols-2 gap-sp-4 sm:grid-cols-4">{PERCENTILES.map(({ key, label }) => <StatCell key={key} label={label} value={<Num value={value.portfolio_percentiles?.[key] ?? null} kind="pct" pctMode="ratio" signed={false} digits={0} className="text-base" />} sub={<span className="text-[11px] text-meta">加权分位(0-1 · 显示为 %)</span>} />)}</div><CoverageText coverage={value.coverage} /></>}
      </DataBlock></CardBody>
    </Card>
    {Object.keys(counts).length > 0 ? <Card><SectionHeader title="估值分布" meta={<SourceBadge label="组合估值" endpoint="/analytics/portfolio/valuation" />} /><CardBody className="flex flex-wrap gap-sp-2">{Object.entries(counts).map(([verdict, count]) => <Badge key={verdict} tone={valuationBadgeTone(verdict)}>{verdict} {count}</Badge>)}</CardBody></Card> : null}
  </>;
}

export function IndustryExposureCard({ exposure }: { exposure: ExposureQuery }) {
  return <Card>
    <SectionHeader title="行业暴露" meta={<SourceBadge label="行业暴露(源自风险快照)" endpoint="/analytics/portfolio/risk-exposure#industry_exposure" />} />
    <CardBody><DataBlock query={exposure} isEmpty={(data) => data.length === 0} empty={<EmptyState title="暂无行业暴露" />}>
      {(rows) => <ul className="flex flex-col gap-sp-2">{rows.slice(0, 8).map((row, index) => <li key={row.industry ?? index} className="flex items-center gap-sp-3 text-xs">
        <span className="w-24 shrink-0 truncate text-secondary">{row.industry ?? "—"}</span>
        <Meter value={row.weight != null ? row.weight * 100 : null} tone="brand" className="h-1.5 flex-1" aria-label="行业权重" />
        <Num value={row.weight ?? null} kind="pct" pctMode="ratio" signed={false} digits={1} className="w-12 text-right" />
      </li>)}</ul>}
    </DataBlock></CardBody>
  </Card>;
}
