import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { FreshnessBadge } from "@/components/data/FreshnessBadge";
import { LifecycleBadge } from "@/components/data/LifecycleBadge";
import { SourceBadge } from "@/components/data/SourceBadge";
import { Badge } from "@/components/ui/Badge";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { Num } from "@/components/ui/Num";
import type { useReportsWithFirstDetail } from "@/api/hooks/reports";
import type { useStageByCode } from "@/api/hooks/watchlist";
import { cn } from "@/lib/cn";

type ReportsQuery = ReturnType<typeof useReportsWithFirstDetail>;
type Stages = ReturnType<typeof useStageByCode>;

export function LabLibraryList({ list, stages, activeId, onSelect }: { list: ReportsQuery; stages: Stages; activeId?: number; onSelect: (id: number) => void }) {
  return <Card>
    <SectionHeader title="研报库" meta={<SourceBadge label="报告" endpoint="/reports" />} />
    <CardBody className="py-sp-1">
      <div data-testid="lab-report-list-frame" className="h-[320px] overflow-y-auto overscroll-contain lg:h-auto lg:overflow-visible">
        <DataBlock query={list} skeletonHeight={320} isEmpty={(data) => data.length === 0} empty={<EmptyState title="暂无报告" />} errorMessage="报告列表读取失败">
          {(rows) => {
            const anyConfidence = rows.some((report) => typeof report.confidence === "number");
            return <>
              {!anyConfidence ? <p className="px-sp-1 pb-sp-2 text-[11px] text-meta">⚪ 列表无 confidence / model 字段(详情页已具);有源即渲、暂不伪造。</p> : null}
              <ul className="flex flex-col divide-y divide-hairline lg:max-h-[520px] lg:overflow-y-auto">
                {rows.map((report) => <li key={String(report.id)}>
                  <button type="button" onClick={() => typeof report.id === "number" && onSelect(report.id)} className={cn("flex w-full flex-col gap-sp-1 py-sp-2 text-left transition-colors hover:opacity-75", report.id === activeId && "border-l-2 border-brand pl-sp-2")}>
                    <div className="flex items-center gap-sp-2">
                      {report.report_type ? <Badge tone="neutral">{report.report_type}</Badge> : null}
                      {report.status ? <Badge tone={report.status === "done" ? "brand" : "info"}>{report.status}</Badge> : null}
                      {typeof report.confidence === "number" ? <span className="ml-auto text-xs text-info"><Num value={Math.max(0, Math.min(1, report.confidence)) * 100} kind="pct" pctMode="percent" signed={false} digits={0} className="text-xs text-info" /> ›</span> : null}
                    </div>
                    <span className="truncate text-sm text-primary">{report.title}</span>
                    <div className="flex items-center gap-sp-2">
                      {report.subject_ts_code ? <span className="num text-[11px] text-meta">{report.subject_ts_code}</span> : null}
                      {report.subject_ts_code ? <LifecycleBadge stage={stages.get(report.subject_ts_code)} /> : null}
                      <FreshnessBadge at={report.generated_at} />
                    </div>
                  </button>
                </li>)}
              </ul>
            </>;
          }}
        </DataBlock>
      </div>
    </CardBody>
  </Card>;
}
