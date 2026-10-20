import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { DataTable, type Column } from "@/components/data/DataTable";
import { Num } from "@/components/ui/Num";
import { SourceBadge } from "@/components/data/SourceBadge";
import { useDataSourcesHealth } from "@/api/hooks/ops";
import type { DataSource } from "@/api/schemas/ops";
import { StatusLight } from "./opsStatus";

/** 数据源(PAGESPEC §8 · 批9):label/status/latency/最近成功/错误信息(**无 error_rate → 不伪造**)。 */
export function OpsDataSources() {
  const q = useDataSourcesHealth();
  const columns: Column<DataSource>[] = [
    { key: "name", header: "数据源", width: "1.5fr", render: (r) => <span className="truncate text-primary">{r.label ?? r.name ?? r.source_key ?? r.source ?? "—"}</span> },
    { key: "status", header: "状态", width: "0.9fr", render: (r) => <StatusLight status={r.status} /> },
    { key: "lat", header: "延迟(ms)", width: "0.9fr", align: "right", render: (r) => <Num value={r.latency_ms ?? null} kind="int" /> },
    { key: "ok", header: "最近成功", width: "1.3fr", render: (r) => <span className="text-secondary">{r.last_success_at ?? r.last_ok ?? r.last_checked_at ?? "—"}</span> },
    { key: "err", header: "错误信息", width: "1.6fr", render: (r) => (r.error_message ? <span className="truncate text-bull-text" title={r.error_message}>{r.error_message}</span> : <span className="text-meta">—</span>) },
  ];
  return (
    <Card>
      <SectionHeader title="数据源健康" meta={<SourceBadge label="数据源" endpoint="/admin/data-sources/health" />} />
      <CardBody className="py-sp-1">
        <DataBlock query={q} skeletonHeight={420} isEmpty={(d) => d.results.length === 0} empty={<EmptyState title="暂无数据源" />} errorMessage="数据源读取失败">
          {(d) => <DataTable columns={columns} rows={d.results} rowKey={(r, i) => `${r.source_key ?? r.label ?? r.name ?? i}`} maxHeight={460} />}
        </DataBlock>
      </CardBody>
    </Card>
  );
}
