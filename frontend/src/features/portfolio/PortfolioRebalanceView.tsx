import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { DataTable, type Column } from "@/components/data/DataTable";
import { SourceBadge } from "@/components/data/SourceBadge";
import { StatCell } from "@/components/data/StatCell";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { Meter } from "@/components/ui/Meter";
import { Num } from "@/components/ui/Num";
import type { useRebalance } from "@/api/hooks/portfolio";
import type { Rebalance, rebalanceRowSchema } from "@/api/schemas/portfolio";
import type { z } from "zod";
import type { RebalanceUnavailableCopy } from "./PortfolioRebalance";

type RebalanceQuery = ReturnType<typeof useRebalance>;
type RebalanceRow = z.infer<typeof rebalanceRowSchema>;

export function RebalanceSuggestionCard({ query, turnover, unavailable, columns, onTurnover }: { query: RebalanceQuery; turnover: number; unavailable: RebalanceUnavailableCopy; columns: Column<RebalanceRow>[]; onTurnover: (value: number) => void }) {
  return <Card>
    <SectionHeader title="优化器调仓建议" meta={<SourceBadge label="调仓" endpoint="/analytics/portfolio/rebalance" />} />
    <CardBody className="flex flex-col gap-sp-2">
      <p className="text-[11px] text-meta">仅建议 · 不执行任何真实下单。</p>
      {query.data?.degraded ? <div className="rounded-card bg-warn-surface px-sp-3 py-sp-2 text-xs text-warn">数据降级:{(query.data.degrade_reasons ?? []).join("、") || "原因未提供"}{(query.data.degrade_reasons ?? []).includes("AUM 不可得") ? " → TCA/容量不可算" : ""}</div> : null}
      <label className="flex items-center gap-sp-3 text-xs text-secondary">换手上限
        <input type="range" min={0.1} max={1} step={0.1} value={turnover} onChange={(event) => onTurnover(Number(event.target.value))} className="flex-1 accent-brand" aria-label="换手上限" />
        <span className="num w-10 text-right text-primary">{Math.round(turnover * 100)}%</span>
      </label>
      <DataBlock query={query} isEmpty={(data: Rebalance) => data.available === false || data.rows.length === 0} empty={<EmptyState title={unavailable.title} description={unavailable.description} />} errorMessage="调仓建议读取失败">
        {(data) => <DataTable columns={columns} rows={data.rows} rowKey={(row, index) => `${row.ts_code ?? index}`} maxHeight={340} />}
      </DataBlock>
    </CardBody>
  </Card>;
}

function ActiveExposureCard({ data }: { data: Rebalance }) {
  const maxAbs = Math.max(1e-9, ...data.active_exposure.map((entry) => Math.abs(entry.active ?? 0)));
  return <Card>
    <SectionHeader title="主动暴露 · vs 基准" />
    <CardBody>{data.active_exposure.length > 0 ? <ul className="flex flex-col gap-sp-2">
      {data.active_exposure.slice(0, 8).map((entry, index) => {
        const width = Math.min(50, (Math.abs(entry.active ?? 0) / maxAbs) * 50);
        return <li key={entry.industry ?? index} className="flex items-center gap-sp-3 text-xs">
          <span className="w-20 shrink-0 truncate text-secondary">{entry.industry ?? "—"}</span>
          <Meter kind="diverging" value={((entry.active ?? 0) >= 0 ? 1 : -1) * width} className="h-3 flex-1" aria-label="主动暴露" />
          <Num value={entry.active ?? null} kind="pct" pctMode="percent" tone="auto" className="w-14 text-right" />
        </li>;
      })}
    </ul> : <p className="text-xs text-meta">暂无主动暴露数据</p>}</CardBody>
  </Card>;
}

function CostCapacityCards({ data }: { data: Rebalance }) {
  return <div className="flex flex-col gap-sp-3">
    {data.tca.length > 0 ? <Card><SectionHeader title="交易成本分析 · TCA" /><CardBody className="grid grid-cols-2 gap-sp-4">{data.tca.map((entry, index) => <StatCell key={entry.label ?? index} label={entry.label ?? "—"} value={<Num value={entry.value ?? null} kind="plain" title={entry.unit ?? undefined} />} />)}</CardBody><CardBody className="pt-0 text-[11px] text-meta">TCA 为组合汇总指标(后端非逐标的);逐标的成本待后端。</CardBody></Card>
      : data.degraded ? <Card><SectionHeader title="交易成本分析 · TCA" /><CardBody className="text-xs text-meta">TCA 不可算:{(data.degrade_reasons ?? []).join("、") || "数据降级"}(不以 0 代缺,不造值)。</CardBody></Card> : null}
    <Card><SectionHeader title="组合容量" /><CardBody className="flex flex-col gap-sp-2">
      {data.capacity ? <div className="grid grid-cols-2 gap-sp-4"><StatCell label="可容纳市值" value={<Num value={data.capacity.capacity_mv ?? null} kind="large" />} /><StatCell label="建仓天数" value={<Num value={data.capacity.days_to_build ?? null} kind="plain" />} /></div>
        : <p className="text-xs text-meta">{data.degraded ? `组合容量不可算:${(data.degrade_reasons ?? []).join("、") || "数据降级"}(不造值)。` : "组合容量口径未标定(后端 capacity=null),待 TCA/ADV 标定后接入,不伪造。"}</p>}
    </CardBody></Card>
  </div>;
}

export function RebalanceDetails({ query }: { query: RebalanceQuery }) {
  return <DataBlock query={query} isEmpty={(data: Rebalance) => data.available === false} empty={<span className="hidden" />}>
    {(data) => <div className="grid grid-cols-1 gap-sp-3 lg:grid-cols-2"><ActiveExposureCard data={data} /><CostCapacityCards data={data} /></div>}
  </DataBlock>;
}
