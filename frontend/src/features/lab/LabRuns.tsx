import { useState } from "react";
import { Play } from "lucide-react";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { SourceBadge } from "@/components/data/SourceBadge";
import { AgentRunTimeline } from "@/components/data/AgentRunTimeline";
import {
  useResearchTasks,
  useStartEventReport,
  useStartPremarketBrief,
  useStartResearchTask,
} from "@/api/hooks/research";
import type { ResearchTask } from "@/api/schemas/research";
import { Input } from "@/components/ui/Input";
import { AsyncTaskConflictNotice } from "@/components/data/AsyncTaskConflictNotice";

/** 个股研判发起卡(带 code 输入)。 */
function StockRunCard({ onStart, pending }: { onStart: (ts: string) => void; pending: boolean }) {
  const [code, setCode] = useState("");
  const [confirming, setConfirming] = useState(false);
  return (
    <Card>
      <CardBody className="flex flex-col gap-sp-2">
        <span className="text-sm font-medium text-primary">个股研判</span>
        <span className="text-xs text-meta">九段结构化 AI 研判</span>
        <Input
          uiSize="sm"
          value={code}
          onChange={(e) => setCode(e.target.value)}
          placeholder="600519.SH"
          className="num"
        />
        <Button variant="primary" size="sm" disabled={pending || !code.trim()} onClick={() => setConfirming(true)}>
          <Play size={13} aria-hidden /> 发起
        </Button>
      </CardBody>
      <Dialog
        open={confirming}
        onOpenChange={setConfirming}
        title="发起个股研判"
        description={`确认对 ${code.trim().toUpperCase()} 发起九段结构化研判任务？`}
        footer={
          <>
            <Button size="sm" onClick={() => setConfirming(false)}>取消</Button>
            <Button variant="primary" size="sm" disabled={pending} onClick={() => { onStart(code.trim().toUpperCase()); setConfirming(false); }}>确认发起</Button>
          </>
        }
      />
    </Card>
  );
}

function ReportRunCard({ label, description, pending, taskId, onStart }: { label: string; description: string; pending: boolean; taskId?: string | number | null; onStart: () => void }) {
  const [confirming, setConfirming] = useState(false);
  return (
    <Card>
      <CardBody className="flex h-full flex-col gap-sp-2">
        <span className="text-sm font-medium text-primary">{label}</span>
        <span className="text-xs text-meta">{description}</span>
        {taskId != null ? <span className="num text-[11px] text-meta">任务 {taskId}</span> : null}
        <div className="flex-1" />
        <Button variant="secondary" size="sm" disabled={pending} onClick={() => setConfirming(true)}>
          <Play size={13} aria-hidden /> {pending ? "运行中…" : "发起"}
        </Button>
      </CardBody>
      <Dialog
        open={confirming}
        onOpenChange={setConfirming}
        title={`发起${label}`}
        description={`确认创建${label}异步任务？任务发起后可在下方时间线查看进度。`}
        footer={
          <>
            <Button size="sm" onClick={() => setConfirming(false)}>取消</Button>
            <Button variant="primary" size="sm" disabled={pending} onClick={() => { onStart(); setConfirming(false); }}>确认发起</Button>
          </>
        }
      />
    </Card>
  );
}

/** labRuns(PAGESPEC §7 `.dc 782`):3 发起卡(个股研判/盘前简报/事件研报)+ 任务运行时间线。 */
export function LabRuns() {
  const tasks = useResearchTasks();
  const start = useStartResearchTask();
  const premarket = useStartPremarketBrief();
  const eventReport = useStartEventReport();
  return (
    <div className="flex flex-col gap-sp-3">
      <div className="grid grid-cols-1 gap-sp-3 sm:grid-cols-3">
        <StockRunCard onStart={(ts) => start.mutate({ task_type: "stock_analysis", ts_code: ts })} pending={start.isPending} />
        <ReportRunCard label="盘前简报" description="每日开盘前全市场简报" pending={premarket.isPending} taskId={premarket.taskId} onStart={() => premarket.mutate()} />
        <ReportRunCard label="事件研报" description="热点事件链深度研报" pending={eventReport.isPending} taskId={eventReport.taskId} onStart={() => eventReport.mutate()} />
      </div>
      <AsyncTaskConflictNotice conflict={start.conflict} />
      <AsyncTaskConflictNotice conflict={premarket.conflict} />
      <AsyncTaskConflictNotice conflict={eventReport.conflict} />

      <Card>
        <SectionHeader title="任务运行" meta={<SourceBadge label="任务" endpoint="/tasks" />} />
        <CardBody className="py-sp-1">
          <DataBlock query={tasks} isEmpty={(d) => d.length === 0} empty={<EmptyState title="暂无运行任务" description="从上方发起研究运行" />} errorMessage="任务读取失败">
            {(rows: ResearchTask[]) => {
              // 真环境 tasks 全历史可几十条 → 取最新 20(created_at desc,无则保序)、别爆屏。
              const recent = [...rows].sort((a, b) => String(b.created_at ?? "").localeCompare(String(a.created_at ?? ""))).slice(0, 20);
              return (
                <>
                  {rows.length > recent.length ? <p className="mb-sp-2 text-[11px] text-meta">近 {recent.length} 条(共 {rows.length})</p> : null}
                  <AgentRunTimeline tasks={recent} />
                </>
              );
            }}
          </DataBlock>
        </CardBody>
      </Card>
    </div>
  );
}
