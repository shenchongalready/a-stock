import type { ReactNode } from "react";
import { Play } from "lucide-react";
import { AsyncTaskConflictNotice } from "@/components/data/AsyncTaskConflictNotice";
import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { DataTable, type Column } from "@/components/data/DataTable";
import { SourceBadge } from "@/components/data/SourceBadge";
import { SuperChart } from "@/components/charts/SuperChartLazy";
import type { LinePoint } from "@/components/charts/SuperChart";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { Num, priceTone } from "@/components/ui/Num";
import type { useFactorIcSeries, useQuantFactors } from "@/api/hooks/quant";
import type { FactorIcSeries, QuantFactorDefinition } from "@/api/schemas/quant";
import { dayTime } from "@/lib/chartTime";

export type FactorRow = QuantFactorDefinition & { _rankIc?: number | null; _posIc?: number | null };
type FactorsQuery = ReturnType<typeof useQuantFactors>;
type IcQuery = ReturnType<typeof useFactorIcSeries>;

export function FactorCatalogCard({ query, rows, columns, onSelect }: { query: FactorsQuery; rows: FactorRow[]; columns: Column<FactorRow>[]; onSelect: (id: string) => void }) {
  return <Card>
    <SectionHeader title="因子 Alpha Zoo" meta={<span className="text-xs text-meta">alpha101 / gtja191 / qlib158 / academic</span>} action={<SourceBadge label="因子目录" endpoint="/quant/factors" />} />
    <CardBody className="py-sp-1">
      <p className="px-sp-1 pb-sp-2 text-[11px] text-meta">RankIC / 正IC率 ← catalog 内联 IC(BE-013 ⑮·滚动前瞻验证·非实时)、缺则 factor-conclusions 关联;未有则 —,不伪造。</p>
      {query.data?.query_version === "alpha_zoo_v2_unitfix" ? <p className="flex items-center gap-sp-2 px-sp-1 pb-sp-2 text-[11px]"><Badge tone="info">v2_unitfix</Badge><span className="text-meta">修正 amount/vol 单位口径;历史 v2 值口径不同,不可直接对比。</span></p> : null}
      {query.data && query.data.rows.length < query.data.total ? <p role="status" className="mx-sp-1 mb-sp-2 rounded-chip bg-error-surface px-sp-3 py-sp-2 text-xs text-secondary">目录仅加载 {query.data.rows.length}/{query.data.total}，当前列表为部分结果。</p> : null}
      <DataBlock query={query} isEmpty={(data) => data.rows.length === 0} empty={<EmptyState title="暂无因子" />} errorMessage="因子目录读取失败">
        {() => <DataTable columns={columns} rows={rows} rowKey={(row) => row.id} onRowClick={(row) => onSelect(row.id)} maxHeight={480} />}
      </DataBlock>
    </CardBody>
  </Card>;
}

function StatFour({ label, node }: { label: string; node: ReactNode }) {
  return <div><div className="text-[10.5px] text-meta">{label}</div><div className="num mt-sp-1">{node}</div></div>;
}

export function FactorIcCard({ query, ic, activeId, activeRow, armed, onArm }: { query: FactorsQuery; ic: IcQuery; activeId?: string; activeRow?: FactorRow; armed: boolean; onArm: () => void }) {
  const stats = ic.data?.stats;
  return <Card>
    <SectionHeader title={`IC 时序${activeId ? ` · ${activeId}` : ""}`} meta={<span className="text-xs text-meta">柱=单期 IC,黄线=滚动均值</span>} />
    <CardBody>
      <AsyncTaskConflictNotice conflict={ic.conflict} className="mb-sp-3" />
      {!armed ? <EmptyState kind="action" title="点击查看 IC" description="IC 时序由后端 bench 重算生成(异步任务·会写入快照),不随选中自动触发;左表 RankIC / 正IC率为已有缓存,可直接参考。" action={<Button variant="primary" size="sm" disabled={activeId == null} onClick={onArm}><Play size={14} aria-hidden /> 查看 IC · 触发重算</Button>} /> : <DataBlock query={ic} isEmpty={(data: FactorIcSeries) => data.available === false || data.points.length === 0} empty={<EmptyState title="IC 缓存待计算" description="因子 bench 异步(missing_cache),未回前不伪造。" />}>
        {(data) => {
          const line: LinePoint[] = data.points.filter((point) => point.ic != null).map((point) => ({ time: dayTime(point.date), value: point.ic as number }));
          return <SuperChart kind="line" line={line} height={280} source={<SourceBadge label="RankIC 时序" />} />;
        }}
      </DataBlock>}
      <div className="mt-sp-3 grid grid-cols-4 gap-sp-2 border-t border-hairline pt-sp-3">
        <StatFour label="IC 均值" node={<Num value={stats?.ic_mean ?? null} kind="plain" digits={3} tone={priceTone(stats?.ic_mean)} className="text-sm" />} />
        <StatFour label="IR" node={<Num value={stats?.ir ?? null} kind="plain" digits={2} className="text-sm" />} />
        <StatFour label="胜率" node={<Num value={stats?.win_rate ?? null} kind="pct" pctMode="ratio" signed={false} className="text-sm" />} />
        <StatFour label="覆盖度" node={<Num value={stats?.sample_size ?? null} kind="int" className="text-sm" />} />
      </div>
      {stats && (stats.ir == null || stats.win_rate == null) ? <p className="mt-sp-1 text-[10.5px] text-meta">IR / 胜率 后端 bench 暂未产出(BE-HANDOFF-005/007)→ 诚实 —。</p> : null}
      {activeRow?.ic_as_of ? <p className="mt-sp-1 text-[10.5px] text-meta">IC as-of {activeRow.ic_as_of}{activeRow.ic_available === false ? " · 缓存待刷新" : ""}(滚动前瞻·非实时)</p> : null}
      {query.data?.query_version === "alpha_zoo_v2_unitfix" ? <p className="mt-sp-1 text-[10.5px] text-meta">v2_unitfix:修正 amount/vol 单位口径;历史 v2 值口径不同,不可直接对比。</p> : null}
    </CardBody>
  </Card>;
}
