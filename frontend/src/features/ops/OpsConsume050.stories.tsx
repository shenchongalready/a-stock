import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { Badge } from "@/components/ui/Badge";
import { dataSyncCoverageFixture } from "@/api/msw/ops-fixtures";
import { LazyMountSkeleton } from "@/components/data/LazyMount";
import { OpsStrategyAudit } from "./OpsSync";

/** FE-050-A 视觉基线:首屏稳定占位 + 滚动进入后的独立真实区块。 */
export const LazyMountStates = () => (
  <div className="flex w-[760px] flex-col gap-sp-4 rounded-card bg-page p-sp-4">
    <Card tone="dark">
      <SectionHeader title={<span className="text-on-dark">首屏 · 系统健康已挂载</span>} />
      <CardBody className="flex items-center gap-sp-3">
        <Badge tone="live">服务正常</Badge>
        <span className="text-xs text-on-dark-3">仅健康组发起请求</span>
      </CardBody>
    </Card>
    <div className="grid grid-cols-2 gap-sp-3">
      <LazyMountSkeleton label="数据同步" minHeight={170} />
      <LazyMountSkeleton label="审计" minHeight={170} />
    </div>
    <Card>
      <SectionHeader title="滚动后 · 数据同步已挂载" meta={<Badge tone="info">独立加载</Badge>} />
      <CardBody className="grid grid-cols-3 gap-sp-3 text-xs text-secondary">
        <span className="rounded-btn bg-sunken p-sp-3">策略 4 项</span>
        <span className="rounded-btn bg-sunken p-sp-3">数据集 2 项</span>
        <span className="rounded-btn bg-sunken p-sp-3">覆盖缺口 1 项</span>
      </CardBody>
    </Card>
  </div>
);

const visualAudit = {
  ...dataSyncCoverageFixture,
  generated_at: "2026-07-10T10:00:00+08:00",
  source_latest_date: "2026-07-09",
};

/** FE-050-B 视觉基线:snapshot / null 空态 / 刷新中三态。 */
export const AuditStates = () => (
  <div className="grid w-[920px] grid-cols-2 gap-sp-4 rounded-card bg-page p-sp-4">
    <OpsStrategyAudit
      audit={visualAudit}
      available
      generatedAt={visualAudit.generated_at}
      source="coverage_snapshot"
      refreshHint="POST /admin/data-sync/coverage-snapshot/async"
      refreshing={false}
      onRefresh={() => {}}
    />
    <OpsStrategyAudit audit={null} available={false} refreshing={false} onRefresh={() => {}} />
    <div className="col-span-2">
      <OpsStrategyAudit audit={null} available={false} refreshing onRefresh={() => {}} />
    </div>
  </div>
);
