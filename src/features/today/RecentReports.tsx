import { useNavigate } from "react-router-dom";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { SourceBadge } from "@/components/data/SourceBadge";
import { FreshnessBadge } from "@/components/data/FreshnessBadge";
import { Badge } from "@/components/ui/Badge";
import { useReports } from "@/api/hooks/reports";
import { reportDest } from "@/app/iaBoundary";

/** 最近 AI 研报(PAGESPEC §1 `.dc 382`)。FE-6 边界:行=研判完成通知 → 个股验证工位;「研报库 ›」→ 研究中心档案。 */
export function RecentReports() {
  const navigate = useNavigate();
  const q = useReports({ limit: 5 });
  return (
    <Card>
      <SectionHeader
        title="最近 AI 研报"
        meta={<SourceBadge label="研报库" endpoint="/reports" />}
        action={
          <button type="button" onClick={() => navigate("/lab#sec-library")} className="text-xs text-brand hover:text-brand-hover">
            研报库 ›
          </button>
        }
      />
      <CardBody className="py-sp-1">
        <DataBlock query={q} skeletonHeight={195} isEmpty={(d) => d.length === 0} empty={<EmptyState title="暂无研报" />}>
          {(rows) => (
            <ul className="divide-y divide-hairline">
              {rows.slice(0, 5).map((r) => (
                <li key={r.id}>
                  <button
                    type="button"
                    onClick={() => navigate(reportDest(r.subject_ts_code))}
                    className="flex w-full items-center gap-sp-3 py-sp-2 text-left hover:opacity-75"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-sm text-primary">{r.title}</div>
                      <div className="mt-0.5 flex items-center gap-sp-2">
                        <Badge tone="neutral">{r.report_type}</Badge>
                        <FreshnessBadge at={r.generated_at} />
                      </div>
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </DataBlock>
      </CardBody>
    </Card>
  );
}
