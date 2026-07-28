import { Power } from "lucide-react";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { DataTable, type Column } from "@/components/data/DataTable";
import { Num } from "@/components/ui/Num";
import { Badge } from "@/components/ui/Badge";
import { SourceBadge } from "@/components/data/SourceBadge";
import { useSchedulerStatus, useSchedulerRuns, useToggleSchedulerJob } from "@/api/hooks/ops";
import type { SchedulerRun, SchedulerJob } from "@/api/schemas/ops";
import { StatusLight } from "./opsStatus";
import { OpsConfirmButton } from "./OpsConfirmButton";

/** 调度(PAGESPEC §8 · 批9):作业(cron←schedule_summary/last_run_at/next_run_at/启停 toggle)+ 运行记录。 */
export function OpsScheduler() {
  const status = useSchedulerStatus();
  const runs = useSchedulerRuns();
  const toggle = useToggleSchedulerJob();

  const jobCols: Column<SchedulerJob>[] = [
    { key: "name", header: "作业", width: "1.8fr", render: (r) => (
      <span className="flex min-w-0 flex-col">
        <span className="truncate text-primary">{r.name ?? "—"}</span>
        {r.description ? <span className="truncate text-[11px] text-meta">{r.description}</span> : null}
      </span>
    ) },
    { key: "cron", header: "调度", width: "1.4fr", render: (r) => <span className="truncate text-secondary">{r.schedule_summary ?? r.cron ?? "—"}</span> },
    { key: "last", header: "上次运行", width: "1.3fr", render: (r) => <span className="text-secondary">{r.last_run_at ?? "—"}</span> },
    { key: "next", header: "下次运行", width: "1.3fr", render: (r) => <span className="text-secondary">{r.next_run_at ?? "—"}</span> },
    { key: "en", header: "状态", width: "0.8fr", render: (r) => <Badge tone={r.enabled ? "live" : "neutral"}>{r.enabled ? "已启用" : "停用"}</Badge> },
    {
      key: "act",
      header: "",
      width: "1fr",
      align: "right",
      render: (r) =>
        r.name ? (
          <OpsConfirmButton
            label={r.enabled ? "停用" : "启用"}
            icon={<Power size={12} aria-hidden />}
            title={`${r.enabled ? "停用" : "启用"}调度作业 · ${r.name}`}
            description={`确认${r.enabled ? "停用" : "启用"}「${r.name}」?这会改变后端定时调度行为。`}
            confirmText={r.enabled ? "确认停用" : "确认启用"}
            pending={toggle.isPending}
            onConfirm={() => toggle.mutate({ name: r.name as string, enabled: !r.enabled })}
          />
        ) : null,
    },
  ];

  const runCols: Column<SchedulerRun>[] = [
    { key: "job", header: "任务", width: "1.8fr", render: (r) => <span className="truncate text-primary">{r.job_name ?? r.job ?? "—"}</span> },
    { key: "status", header: "状态", width: "1fr", render: (r) => <StatusLight status={r.status} /> },
    { key: "start", header: "开始", width: "1.4fr", render: (r) => <span className="text-secondary">{r.started_at ?? "—"}</span> },
    { key: "att", header: "尝试", width: "0.7fr", align: "right", render: (r) => <Num value={r.attempt_count ?? null} kind="int" className="text-meta" /> },
    { key: "dur", header: "耗时(ms)", width: "1fr", align: "right", render: (r) => <Num value={r.latency_ms ?? r.duration_ms ?? null} kind="int" /> },
  ];

  return (
    <div className="flex flex-col gap-sp-3">
      <Card>
        <SectionHeader
          title="调度作业"
          meta={status.data ? <span className="text-xs text-meta">{status.data.jobs.length} 项 · {status.data.jobs.filter((j) => j.enabled).length} 启用</span> : undefined}
          action={<SourceBadge label="调度" endpoint="/scheduler/status" />}
        />
        <CardBody className="py-sp-1">
          <DataBlock query={status} skeletonHeight={160} isEmpty={(s) => s.jobs.length === 0} empty={<EmptyState title="暂无调度作业" />} errorMessage="调度状态读取失败">
            {(s) => <DataTable columns={jobCols} rows={s.jobs} rowKey={(r, i) => `${r.name ?? i}`} maxHeight={360} />}
          </DataBlock>
        </CardBody>
      </Card>
      <Card>
        <SectionHeader title="运行记录" meta={<SourceBadge label="运行" endpoint="/scheduler/runs" />} />
        <CardBody className="py-sp-1">
          <DataBlock query={runs} skeletonHeight={360} isEmpty={(d) => d.length === 0} empty={<EmptyState title="暂无运行记录" />} errorMessage="运行记录读取失败">
            {(rows) => <DataTable columns={runCols} rows={rows} rowKey={(r, i) => `${r.id ?? i}`} maxHeight={360} />}
          </DataBlock>
        </CardBody>
      </Card>
    </div>
  );
}
