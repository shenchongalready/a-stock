import type { Story } from "@ladle/react";
import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { ShadowUploadEntryView, type ShadowUploadState } from "./ShadowUploadEntry";

const STATES: Array<{ state: ShadowUploadState; label: string; fileName?: string; errorSummary?: string }> = [
  { state: "idle", label: "初始" },
  { state: "reading", label: "读取编码", fileName: "broker-trades-2026Q2.xlsx" },
  { state: "uploading", label: "上传", fileName: "broker-trades-2026Q2.xlsx" },
  { state: "running", label: "任务运行", fileName: "broker-trades-2026Q2.xlsx" },
  { state: "failed", label: "失败", fileName: "broker-trades-2026Q2.xlsx", errorSummary: "流水缺少可识别的成交记录" },
  { state: "timedOut", label: "超时", fileName: "broker-trades-2026Q2.xlsx" },
];

export const EntryStates: Story = () => (
  <div className="grid max-w-6xl grid-cols-1 gap-sp-4 md:grid-cols-2">
    {STATES.map((item) => (
      <Card key={item.state}>
        <SectionHeader title={item.label} />
        <CardBody>
          <ShadowUploadEntryView
            state={item.state}
            fileName={item.fileName}
            errorSummary={item.errorSummary}
            onChoose={() => {}}
            onContinueTask={() => {}}
          />
        </CardBody>
      </Card>
    ))}
  </div>
);
