import { RefreshCw } from "lucide-react";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { StatCell } from "@/components/data/StatCell";
import { EmptyState } from "@/components/ui/DataBlock";
import { Num } from "@/components/ui/Num";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { SourceBadge } from "@/components/data/SourceBadge";
import { FreshnessBadge } from "@/components/data/FreshnessBadge";
import { AsyncTaskConflictNotice } from "@/components/data/AsyncTaskConflictNotice";
import type { AsyncTaskConflict } from "@/api/async-task-conflict";
import type { CoverageSnapshot } from "@/api/schemas/ops";
import { StatusLight } from "./opsStatus";

interface AuditProps {
  audit?: CoverageSnapshot | null;
  available?: boolean | null;
  generatedAt?: string | null;
  source?: "coverage_snapshot" | null;
  refreshHint?: string | null;
  refreshing: boolean;
  failed?: boolean;
  errorSummary?: string | null;
  conflict?: AsyncTaskConflict | null;
  onRefresh: () => void;
}

function AuditRefreshButton({
  refreshHint,
  refreshing,
  onRefresh,
}: AuditProps) {
  return (
    <Button
      size="sm"
      onClick={onRefresh}
      disabled={refreshing}
      title={refreshHint ?? undefined}
    >
      <RefreshCw
        size={13}
        className={refreshing ? "animate-spin" : undefined}
        aria-hidden
      />
      {refreshing ? "刷新中…" : "刷新审计"}
    </Button>
  );
}

function EmptyAuditCard(props: AuditProps) {
  const { refreshing, failed, errorSummary, conflict } = props;
  return (
    <Card>
      <SectionHeader
        title="审计快照"
        meta={
          <SourceBadge
            label="Coverage snapshot"
            endpoint="/admin/data-sync/strategy#audit"
          />
        }
      />
      <CardBody>
        <AsyncTaskConflictNotice conflict={conflict} className="mb-sp-2" />
        <EmptyState
          kind="action"
          title={refreshing ? "审计快照刷新中" : "暂无审计快照"}
          description={
            failed
              ? `刷新失败${errorSummary ? `:${errorSummary}` : ""},可重试。`
              : "点击刷新后异步生成;本页不会同步执行耗时精确审计。"
          }
          action={<AuditRefreshButton {...props} />}
        />
      </CardBody>
    </Card>
  );
}

function ReadyAuditCard({
  audit,
  generatedAt,
  source,
  refreshing,
  conflict,
  ...refreshProps
}: AuditProps & { audit: CoverageSnapshot }) {
  const counts = Object.entries(audit.status_counts).filter(
    ([, value]) => typeof value === "number" || typeof value === "string",
  );
  const freshnessAt = generatedAt ?? audit.generated_at;
  return (
    <Card>
      <SectionHeader
        title="审计快照"
        meta={
          <>
            <SourceBadge
              label={
                source === "coverage_snapshot"
                  ? "Coverage snapshot"
                  : "审计快照"
              }
              endpoint="/admin/data-sync/strategy#audit"
            />
            {freshnessAt ? (
              <FreshnessBadge at={freshnessAt} />
            ) : (
              <Badge tone="warn">生成时间未知</Badge>
            )}
          </>
        }
        action={
          <AuditRefreshButton
            audit={audit}
            generatedAt={generatedAt}
            source={source}
            refreshing={refreshing}
            conflict={conflict}
            {...refreshProps}
          />
        }
      />
      <CardBody className="flex flex-col gap-sp-3">
        <AsyncTaskConflictNotice conflict={conflict} />
        <div className="flex flex-wrap items-center gap-sp-3 text-xs text-secondary">
          <StatusLight status={audit.status} />
          <span>数据截至 {audit.source_latest_date ?? "—"}</span>
          {refreshing ? <Badge tone="info">刷新中</Badge> : null}
        </div>
        {counts.length > 0 ? (
          <div className="grid grid-cols-2 gap-sp-3 sm:grid-cols-4">
            {counts.slice(0, 4).map(([key, value]) => (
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
            value={audit.datasets.length}
            kind="int"
            className="text-secondary"
          />{" "}
          · 覆盖缺口{" "}
          <Num
            value={audit.coverage_issues.length}
            kind="int"
            className="text-secondary"
          />
        </p>
      </CardBody>
    </Card>
  );
}

export function OpsStrategyAudit(props: AuditProps) {
  if (props.available === false || !props.audit)
    return <EmptyAuditCard {...props} />;
  return <ReadyAuditCard {...props} audit={props.audit} />;
}
