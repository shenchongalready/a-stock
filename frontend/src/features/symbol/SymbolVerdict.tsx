import { useNavigate } from "react-router-dom";
import { ClipboardCheck } from "lucide-react";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { SourceBadge } from "@/components/data/SourceBadge";
import { VerdictReport } from "@/components/data/VerdictReport";
import { useStockReports, useAnalyzeStock } from "@/api/hooks/symbol";
import { useReportDetail } from "@/api/hooks/reports";
import { AsyncTaskConflictNotice } from "@/components/data/AsyncTaskConflictNotice";
import { isRetractedReport } from "@/api/schemas/reports";
import { SymbolAnalysisFailureNotice } from "./SymbolAnalysisFailureNotice";

/** Z3 结构化研判 9 段(PAGESPEC §2 `.dc 2277-2310`):最新 stock_analysis 报告 → VerdictReport + 采纳为决策卡 CTA。 */
export function SymbolVerdict({ code }: { code: string }) {
  const navigate = useNavigate();
  const reports = useStockReports(code);
  const latestId = typeof reports.data?.[0]?.id === "number" ? reports.data[0].id : undefined;
  const detail = useReportDetail(latestId);
  const analyze = useAnalyzeStock(code);
  // P2-C:段数动态 ← 报告 sections.length(不写死「9 段」);未加载则不显 badge。
  const retracted = detail.data ? isRetractedReport(detail.data) : false;
  const segCount = retracted ? undefined : detail.data?.sections?.length;

  return (
    <Card>
      <SectionHeader
        title={
          <span className="flex items-center gap-sp-2">
            结构化研判
            {segCount != null && segCount > 0 ? <Badge tone="neutral">{segCount} 段</Badge> : null}
          </span>
        }
        meta={<SourceBadge label="AI 研判" endpoint="/reports(stock_analysis)" />}
      />
      <CardBody className="flex flex-col gap-sp-3">
        <p className="text-xs text-meta">每段结论附置信度与可信引用;无引用不渲染断言、不伪造。</p>
        <DataBlock
          query={reports} skeletonHeight={300}
          isEmpty={(d) => d.length === 0}
          empty={
            <EmptyState
              kind="action"
              title="暂无研判报告"
              description="对该股发起 AI 九段研判"
              action={
                <div className="flex flex-col items-center gap-sp-2">
                  <AsyncTaskConflictNotice conflict={analyze.conflict} />
                  <SymbolAnalysisFailureNotice message={analyze.failureMessage} />
                  <Button variant="primary" size="sm" disabled={analyze.isPending} onClick={() => analyze.mutate()}>
                    {analyze.isPending ? "分析中…" : "重新分析"}
                  </Button>
                </div>
              }
            />
          }
        >
          {() => (
            <DataBlock query={detail} skeletonHeight={260} errorMessage="研判读取失败">
              {(r) => (
                <div className="flex flex-col gap-sp-4">
                  <VerdictReport report={r} />
                  {/* A5 采纳为决策卡 CTA(FE-F101-FIX2·BE-018 契约定稿):source_report_id 恒=
                      report_documents.id(=detail 顶层 r.id·恒在);旧 ID 走后端可选 source_legacy_report_id、
                      前端不传(二选一必填·都传 422)。d49e740 的 legacy 传值+null 禁用已撤(无此防御需求)。 */}
                  {!isRetractedReport(r) ? <div className="flex flex-wrap items-center justify-between gap-sp-3 rounded-card border border-line bg-sunken px-sp-4 py-sp-3">
                    <p className="text-xs text-secondary">采纳本研判到决策中心建卡,继承引用与置信;仅生成模拟计划,绝不下单。</p>
                    <button
                      type="button"
                      onClick={() =>
                        navigate("/decision", {
                          state: { adoptFrom: { ts_code: code, source_report_id: r.id, confidence: r.confidence ?? null } },
                        })
                      }
                      className="inline-flex items-center gap-sp-2 rounded-btn bg-dark px-sp-4 py-sp-2 text-sm font-medium text-on-dark transition-colors hover:bg-dark-hover"
                    >
                      <ClipboardCheck size={14} aria-hidden /> 采纳为决策卡
                    </button>
                  </div> : null}
                </div>
              )}
            </DataBlock>
          )}
        </DataBlock>
      </CardBody>
    </Card>
  );
}
