import { FileWarning } from "lucide-react";
import type { Citation } from "@/api/schemas/citation";
import type { ReportDetail, ReportSection } from "@/api/schemas/reports";
import { formatMinuteTime } from "@/lib/format";
import { cn } from "@/lib/cn";
import { CitationChip } from "./CitationChip";
import { ConfidenceMeter } from "./ConfidenceMeter";
import { Markdown } from "./MarkdownLazy";
import { citationIdentity, visibleCitations } from "./VerdictReportModel";

export function RetractedVerdict({ report, className }: { report: ReportDetail; className?: string }) {
  return (
    <div className={cn("rounded-card border border-warn/30 bg-warn-surface px-sp-4 py-sp-5", className)} role="status">
      <div className="flex items-start gap-sp-3">
        <FileWarning size={20} className="mt-0.5 shrink-0 text-warn" aria-hidden />
        <div className="flex min-w-0 flex-col gap-sp-2">
          <h2 className="text-base font-semibold text-primary">报告已撤回</h2>
          <p className="text-sm text-secondary">该报告已从可用研判中撤回，正文与证据不再展示。</p>
          <dl className="grid gap-sp-1 text-xs text-meta sm:grid-cols-[auto_1fr] sm:gap-x-sp-3">
            <dt>撤回原因</dt><dd className="text-secondary">{report.retracted_reason?.trim() || "未提供"}</dd>
            <dt>撤回时间</dt><dd className="num text-secondary">{formatMinuteTime(report.retracted_at)}</dd>
          </dl>
        </div>
      </div>
    </div>
  );
}

export function VerdictSections({ report, onLocateCitation }: { report: ReportDetail; onLocateCitation?: (citation: Citation) => void }) {
  const sections = report.sections ?? [];
  if (sections.length === 0) return report.content_markdown ? <Markdown>{report.content_markdown}</Markdown> : null;
  const gaps = sections.filter((section) => !section.content);
  const reasons = [...new Set(gaps.map((gap) => gap.missing_reason).filter(Boolean))] as string[];
  return (
    <div className="flex flex-col gap-sp-2">
      {!sections.some((section) => typeof section.confidence === "number") ? <p className="text-[11px] text-meta">⚪ 段级置信度待后端补 sections[].confidence;上方为报告头整体置信。</p> : null}
      {sections.filter((section) => !!section.content).map((section) => <VerdictSection key={section.key} section={section} onLocateCitation={onLocateCitation} />)}
      {gaps.length > 0 ? <div className="rounded-card border border-line bg-sunken px-sp-4 py-sp-3">
        <p className="text-sm text-secondary">{gaps.length} 段缺口:{gaps.map((gap) => gap.title).join(" · ")}</p>
        <p className="mt-sp-1 text-xs text-meta">{reasons.length > 0 ? reasons.join(";") : "数据不足,段未生成"}——可在个股页「重新分析」重新发起研判补全。</p>
      </div> : null}
    </div>
  );
}

export function ReportCitationList({ reportId, citations, onLocateCitation }: { reportId: number | string; citations: Citation[]; onLocateCitation?: (citation: Citation) => void }) {
  if (citations.length === 0) return null;
  return <section aria-labelledby={`report-citations-${reportId}`} className="rounded-card border border-line bg-sunken px-sp-4 py-sp-3">
    <h3 id={`report-citations-${reportId}`} className="text-sm font-medium text-primary">报告引用</h3>
    <div className="mt-sp-2 flex flex-wrap gap-sp-1">{citations.map((citation) => <CitationChip key={citationIdentity(citation) ?? undefined} citation={citation} onLocate={onLocateCitation} />)}</div>
  </section>;
}

function VerdictSection({ section, onLocateCitation }: { section: ReportSection; onLocateCitation?: (citation: Citation) => void }) {
  const hasContent = !!section.content;
  const citations = visibleCitations(section.citations ?? []);
  return <details open={hasContent} className="group rounded-card border border-line bg-card">
    <summary className="flex cursor-pointer list-none items-center justify-between gap-sp-2 px-sp-4 py-sp-3">
      <span className="text-sm font-medium text-primary">{section.title}</span>
      <span className="flex items-center gap-sp-3">{typeof section.confidence === "number" ? <ConfidenceMeter value={section.confidence} /> : null}{!hasContent ? <span className="text-xs text-meta">缺口</span> : null}</span>
    </summary>
    <div className="border-t border-hairline px-sp-4 py-sp-3">
      {hasContent ? <Markdown>{section.content as string}</Markdown> : <p className="text-xs text-meta">{section.missing_reason ?? "本段暂无内容(数据不足)"}</p>}
      {citations.length > 0 ? <div className="mt-sp-3 flex flex-wrap gap-sp-1">{citations.map((citation, index) => <CitationChip key={index} citation={citation} onLocate={onLocateCitation} />)}</div> : null}
    </div>
  </details>;
}
