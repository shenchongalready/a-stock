import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { useDataSync, useRefreshCoverageSnapshot, useTriggerSync } from "@/api/hooks/ops";
import { OpsCoverageSnapshotCard, OpsSyncStrategyCard } from "./OpsSyncSections";
export { OpsStrategyAudit } from "./OpsStrategyAudit";

/** 同步(PAGESPEC §8 · 批9):同步策略表(policies)+ 覆盖快照 + 触发同步(写动作确认)。 */
export function OpsSync({ refreshPollMs = 2000 }: { refreshPollMs?: number } = {}) {
  const sync = useDataSync();
  const trigger = useTriggerSync();
  const refreshAudit = useRefreshCoverageSnapshot(refreshPollMs);

  return (
    <div className="flex flex-col gap-sp-3">
      {/* R1-03/FE-050-FIX:strategy 与 coverage 独立五态;coverage 超时不遮住 audit 刷新入口。 */}
      <DataBlock
        query={sync.strategy}
        skeletonHeight={280}
        isEmpty={(data) => data == null}
        empty={<EmptyState title="暂无同步策略" />}
        errorMessage="同步策略读取失败"
      >
        {(data) => <OpsSyncStrategyCard data={data} triggerPending={trigger.isPending} triggerConflict={trigger.conflict} onTrigger={() => trigger.mutate()} refresh={refreshAudit} />}
      </DataBlock>
      <DataBlock
        query={sync.coverageSnapshot}
        skeletonHeight={160}
        isEmpty={(data) => data == null}
        empty={<EmptyState title="暂无覆盖快照" />}
        errorMessage="覆盖快照读取失败"
      >
        {(data) => <OpsCoverageSnapshotCard data={data} refresh={refreshAudit} />}
      </DataBlock>
    </div>
  );
}
