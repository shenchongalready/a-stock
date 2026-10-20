import { FastForward, RefreshCw } from "lucide-react";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { StatCell } from "@/components/data/StatCell";
import { DataTable, type Column } from "@/components/data/DataTable";
import { EmptyState } from "@/components/ui/DataBlock";
import { Num } from "@/components/ui/Num";
import { Button } from "@/components/ui/Button";
import { SourceBadge } from "@/components/data/SourceBadge";
import { AsyncTaskConflictNotice } from "@/components/data/AsyncTaskConflictNotice";
import type { AsyncTaskConflict } from "@/api/async-task-conflict";
import { parseOr } from "@/api/schemas/common";
import {
  dataSyncStrategySchema,
  coverageSnapshotResponseSchema,
  type CoverageSnapshot,
  type DataSyncPolicy,
} from "@/api/schemas/ops";
import { StatusLight } from "./opsStatus";
import { OpsConfirmButton } from "./OpsConfirmButton";
import { OpsStrategyAudit } from "./OpsStrategyAudit";

const STRATEGY_FALLBACK = { policies: [] };
const COVERAGE_FALLBACK = { snapshot: null, refresh_hint: null };
const POLICY_COLUMNS: Column<DataSyncPolicy>[] = [
  {
    key: "label",
    header: "数据集",
    width: "1.6fr",
    render: (row) => (
      <span className="flex min-w-0 flex-col">
        <span className="truncate text-primary">
          {row.label ?? row.key ?? "—"}
        </span>
        {row.table ? (
          <span className="truncate text-[11px] text-meta">{row.table}</span>
        ) : null}
      </span>
    ),
  },
  {
    key: "sla",
    header: "新鲜度 SLA",
    width: "1fr",
    render: (row) => (
      <span className="text-secondary">{row.freshness_sla ?? "—"}</span>
    ),
  },
  {
    key: "status",
    header: "状态",
    width: "1fr",
    render: (row) => <StatusLight status={row.status} />,
  },
];

interface RefreshProps {
  running: boolean;
  failed?: boolean;
  errorSummary?: string | null;
  conflict?: AsyncTaskConflict | null;
  start: () => void;
}

export function OpsSyncStrategyCard({
  data,
  triggerPending,
  triggerConflict,
  onTrigger,
  refresh,
}: {
  data: unknown;
  triggerPending: boolean;
  triggerConflict?: AsyncTaskConflict | null;
  onTrigger: () => void;
  refresh: RefreshProps;
}) {
  const strategy = parseOr(dataSyncStrategySchema, data, STRATEGY_FALLBACK);
  return (
    <div className="flex flex-col gap-sp-3">
      <Card>
        <SectionHeader
          title="同步策略"
          meta={
            <SourceBadge label="策略" endpoint="/admin/data-sync/strategy" />
          }
          action={
            <OpsConfirmButton
              label="触发追平"
              icon={<FastForward size={12} aria-hidden />}
              title="触发数据追平"
              description="按追平计划补齐最新数据(POST /admin/data-sync/catch-up/async)。确认?"
              confirmText="确认追平"
              pending={triggerPending}
              onConfirm={onTrigger}
            />
          }
        />
        <CardBody className="py-sp-1">
          <AsyncTaskConflictNotice
            conflict={triggerConflict}
            className="my-sp-2"
          />
          {strategy.policies.length > 0 ? (
            <DataTable
              columns={POLICY_COLUMNS}
              rows={strategy.policies}
              rowKey={(row, index) => `${row.key ?? row.label ?? index}`}
              maxHeight={340}
            />
          ) : (
            <p className="py-sp-2 text-xs text-meta">暂无同步策略</p>
          )}
        </CardBody>
      </Card>
      <OpsStrategyAudit
        audit={strategy.audit}
        available={strategy.audit_available}
        generatedAt={strategy.audit_generated_at}
        source={strategy.audit_source}
        refreshHint={strategy.refresh_hint}
        refreshing={refresh.running}
        failed={refresh.failed}
        errorSummary={refresh.errorSummary}
        conflict={refresh.conflict}
        onRefresh={refresh.start}
      />
    </div>
  );
}

export function OpsCoverageSnapshotCard({
  data,
  refresh,
}: {
  data: unknown;
  refresh: Pick<RefreshProps, "running" | "start">;
}) {
  const response = parseOr(
    coverageSnapshotResponseSchema,
    data,
    COVERAGE_FALLBACK,
  );
  const coverage = response.snapshot;
  if (!coverage)
    return (
      <EmptyCoverageCard
        refresh={refresh}
        refreshHint={response.refresh_hint}
      />
    );
  return <CoverageSnapshotStats coverage={coverage} />;
}

function EmptyCoverageCard({
  refresh,
  refreshHint,
}: {
  refresh: Pick<RefreshProps, "running" | "start">;
  refreshHint?: string | null;
}) {
  const action = (
    <Button
      size="sm"
      onClick={refresh.start}
      disabled={refresh.running}
      title={refreshHint ?? undefined}
    >
      <RefreshCw
        size={13}
        className={refresh.running ? "animate-spin" : undefined}
        aria-hidden
      />
      {refresh.running ? "刷新中…" : "刷新快照"}
    </Button>
  );
  return (
    <Card>
      <SectionHeader
        title="覆盖快照"
        meta={
          <SourceBadge
            label="覆盖"
            endpoint="/admin/data-sync/coverage-snapshot"
          />
        }
      />
      <CardBody>
        <EmptyState
          kind="action"
          title="暂无覆盖快照"
          description="点击刷新后异步生成;本页不会同步执行耗时审计。"
          action={action}
        />
      </CardBody>
    </Card>
  );
}

function CoverageSnapshotStats({ coverage }: { coverage: CoverageSnapshot }) {
  const counts = Object.entries(coverage.status_counts).filter(
    ([, value]) => typeof value === "number" || typeof value === "string",
  );
  return (
    <Card>
      <SectionHeader
        title="覆盖快照"
        meta={
          <SourceBadge
            label="覆盖"
            endpoint="/admin/data-sync/coverage-snapshot"
          />
        }
      />
      <CardBody className="flex flex-col gap-sp-3">
        {counts.length > 0 ? (
          <div className="grid grid-cols-2 gap-sp-3 sm:grid-cols-4">
            {counts.map(([key, value]) => (
              <StatCell
                key={key}
                label={key}
                value={<Num value={value as number | string} kind="plain" />}
              />
            ))}
          </div>
        ) : null}
        <p className="text-xs text-meta">
          数据集{" "}
          <Num
            value={coverage.datasets.length}
            kind="int"
            className="text-secondary"
          />{" "}
          · 覆盖缺口{" "}
          <Num
            value={coverage.coverage_issues.length}
            kind="int"
            className="text-secondary"
          />
        </p>
      </CardBody>
    </Card>
  );
}
