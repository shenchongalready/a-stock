import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { DataTable, type Column } from "@/components/data/DataTable";
import { Num } from "@/components/ui/Num";
import { Badge } from "@/components/ui/Badge";
import { SourceBadge } from "@/components/data/SourceBadge";
import { useInstruments, useInstrumentTypes } from "@/api/hooks/ops";
import type { Instrument } from "@/api/schemas/ops";

/** 标的(PAGESPEC §8 · 批9):统计条(**前端本地算** total+各类型,无 total/type_counts 信封)+ 列表。 */
export function OpsInstruments() {
  const q = useInstruments({ limit: 500 });
  const types = useInstrumentTypes();
  const rows = q.data ?? [];
  // 本地聚合各类型数量(后端无 type_counts → 前端算,不伪造)。
  const counts = new Map<string, number>();
  for (const r of rows) {
    const t = r.instrument_type ?? "未分类";
    counts.set(t, (counts.get(t) ?? 0) + 1);
  }
  const typeList = types.data && types.data.length > 0 ? types.data : [...counts.keys()];

  const columns: Column<Instrument>[] = [
    { key: "code", header: "代码", width: "1.1fr", render: (r) => <Num value={r.ts_code ?? null} kind="code" className="text-primary" /> },
    { key: "name", header: "名称", width: "1.4fr", render: (r) => <span className="truncate text-primary">{r.name ?? "—"}</span> },
    { key: "ex", header: "交易所", width: "0.9fr", render: (r) => <span className="text-secondary">{r.exchange ?? "—"}</span> },
    { key: "type", header: "类型", width: "1fr", render: (r) => (r.instrument_type ? <Badge tone="neutral">{r.instrument_type}</Badge> : <span>—</span>) },
    { key: "ccy", header: "币种", width: "0.8fr", render: (r) => <span className="text-secondary">{r.currency ?? "—"}</span> },
    { key: "list", header: "上市日", width: "1.1fr", render: (r) => <Num value={r.list_date ?? null} kind="plain" /> },
  ];
  return (
    <Card>
      <SectionHeader title="标的主数据" meta={<SourceBadge label="标的" endpoint="/instruments" />} />
      <CardBody className="flex flex-col gap-sp-3 py-sp-1">
        <DataBlock query={q} skeletonHeight={320} isEmpty={(d) => d.length === 0} empty={<EmptyState title="暂无标的" />} errorMessage="标的读取失败">
          {(list) => (
            <>
              {/* 统计条:总数 + 各类型(前端本地算)。 */}
              <div className="flex flex-wrap items-center gap-sp-2">
                <span className="rounded-chip bg-sunken px-sp-3 py-sp-1 text-xs">
                  总计 <Num value={list.length} kind="int" className="font-semibold text-primary" /> 条
                </span>
                {typeList.map((t) => (
                  <span key={t} className="rounded-chip bg-sunken px-sp-3 py-sp-1 text-xs text-secondary">
                    {t} <Num value={counts.get(t) ?? 0} kind="int" className="font-semibold text-primary" />
                  </span>
                ))}
                <span className="text-[11px] text-meta">· 类型统计前端本地聚合(后端无 type_counts 信封)</span>
              </div>
              <DataTable columns={columns} rows={list} rowKey={(r, i) => `${r.ts_code ?? i}`} maxHeight={480} />
            </>
          )}
        </DataBlock>
      </CardBody>
    </Card>
  );
}
