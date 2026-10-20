import { useState } from "react";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { VerdictReport } from "@/components/data/VerdictReport";
import { useReportsWithFirstDetail, useReportDetail } from "@/api/hooks/reports";
import { useStageByCode } from "@/api/hooks/watchlist";
import { LabLibraryList } from "./LabLibraryList";

export const LAB_REPORT_DETAIL_HEIGHT_PX = 560;
export const LAB_REPORT_LIST_HEIGHT_PX = 320;

/** labLibrary(PAGESPEC §7 `.dc 684`):左 报告列表 | 右 研判全文·引用回放(VerdictReport 复用)。 */
export function LabLibrary() {
  const list = useReportsWithFirstDetail({ limit: 50 });
  const stages = useStageByCode();
  const [selected, setSelected] = useState<number | undefined>(undefined);
  const firstId = typeof list.data?.[0]?.id === "number" ? list.data[0].id : undefined;
  const activeId = selected ?? firstId;
  const detail = useReportDetail(activeId);

  return (
    <div className="grid grid-cols-1 gap-sp-3 lg:grid-cols-[1fr_1.6fr]">
      <LabLibraryList list={list} stages={stages} activeId={activeId} onSelect={setSelected} />

      <Card>
        {/* T1-01:原「推送」占位按钮随 useSendReport 死 hook 一并删(裁定删 hook)。 */}
        <SectionHeader title="研判全文 · 引用回放" />
        <CardBody>
          {/* UPLOAD-LIMITS CLS:390×844 探针单段稳定态 328px、九段最小展开态约1270px；
              移动端固定 560px 内滚，loading/短报告/长报告同高；桌面仅保底、不截断。 */}
          <div
            data-testid="lab-report-detail-frame"
            className="h-[560px] overflow-y-auto overscroll-contain pr-sp-1 lg:h-auto lg:min-h-[560px] lg:overflow-visible lg:pr-0"
          >
            {activeId == null ? (
              <EmptyState title="选择左侧报告查看全文" />
            ) : (
              <DataBlock query={detail} skeletonHeight={LAB_REPORT_DETAIL_HEIGHT_PX} errorMessage="报告读取失败">
                {(r) => <VerdictReport report={r} />}
              </DataBlock>
            )}
          </div>
        </CardBody>
      </Card>
    </div>
  );
}
