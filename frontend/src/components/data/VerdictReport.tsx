import { AlertTriangle } from "lucide-react";
import { isRetractedReport, type ReportDetail } from "@/api/schemas/reports";
import type { Citation } from "@/api/schemas/citation";
import { cn } from "@/lib/cn";
import { ConfidenceMeter } from "./ConfidenceMeter";
import { SourceBadge } from "./SourceBadge";
import { FreshnessBadge } from "./FreshnessBadge";
import { citationIdentity, visibleCitations } from "./VerdictReportModel";
import { ReportCitationList, RetractedVerdict, VerdictSections } from "./VerdictReportSections";

/**
 * AI 研判报告(SPECS ⑧):九段折叠 + 降级横幅(missing_sections)+ 置信度 + 引用定位 + provenance。
 * 无引用不渲染断言(段内容缺则显缺口原因);无置信度显"未知"(ConfidenceMeter 内处理)。
 */
export function VerdictReport({
  report,
  onLocateCitation,
  className,
}: {
  report: ReportDetail;
  onLocateCitation?: (c: Citation) => void;
  className?: string;
}) {
  if (isRetractedReport(report)) {
    return <RetractedVerdict report={report} className={className} />;
  }

  const sections = report.sections ?? [];
  const missing = report.missing_sections ?? [];
  const degraded = missing.length > 0;
  const sectionCitationKeys = new Set<string>();
  sections.forEach((section) => {
    (section.citations ?? []).forEach((citation) => {
      const identity = citationIdentity(citation);
      if (identity) sectionCitationKeys.add(identity);
    });
  });
  const reportCitations = visibleCitations(report.citations ?? [], sectionCitationKeys);

  return (
    <div className={cn("flex flex-col gap-sp-3", className)}>
      {/* 头:标题 + 置信度 + provenance */}
      <div className="flex flex-wrap items-center justify-between gap-sp-3">
        <h2 className="text-lg font-semibold text-primary">{report.title}</h2>
        <div className="flex flex-wrap items-center gap-sp-3">
          <ConfidenceMeter value={report.confidence ?? null} />
          {report.model ? <SourceBadge label={`模型 ${report.model}`} endpoint={report.audit_id ? `audit ${report.audit_id}` : undefined} /> : null}
          <FreshnessBadge at={report.generated_at} />
        </div>
      </div>

      {/* 降级横幅 */}
      {degraded ? (
        <div className="flex items-center gap-sp-2 rounded-chip bg-error-surface px-sp-3 py-sp-2 text-xs text-bull-text">
          <AlertTriangle size={14} aria-hidden />
          降级报告 · {missing.length} 段缺口 · 基于部分数据
        </div>
      ) : null}

      <VerdictSections report={report} onLocateCitation={onLocateCitation} />
      <ReportCitationList reportId={report.id} citations={reportCitations} onLocateCitation={onLocateCitation} />
    </div>
  );
}
