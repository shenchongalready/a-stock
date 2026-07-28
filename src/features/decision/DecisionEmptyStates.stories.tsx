import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { EmptyState } from "@/components/ui/DataBlock";

/**
 * FE-P1-2-FIX2 定高空态(与 DecisionJournal/DecisionAlerts 卡内实现同构):
 * 容器 min-height=skeletonHeight(420/250)·EmptyState 垂直居中——loading/空态/短表落地
 * 三态同高,空态收缩位移归零。目检口径:定高留白观感可接受(不硬塞·过空则调设计)。
 */
export const EmptyStates = () => (
  <div className="flex w-[560px] flex-col gap-sp-4">
    <div className="flex flex-col gap-sp-3" style={{ minHeight: 420 }}>
      <div className="flex flex-1 items-center justify-center rounded-card border border-line bg-card">
        <EmptyState title="暂无决策日志" description="确认执行后按 T+N 回填" />
      </div>
    </div>
    <Card>
      <SectionHeader title="埋伏 / 预警" />
      <CardBody className="py-sp-1">
        <div className="flex flex-col" style={{ minHeight: 250 }}>
          <div className="flex flex-1 items-center justify-center">
            <EmptyState kind="action" title="暂无预警规则" description="新建埋伏以监控触发条件" />
          </div>
        </div>
      </CardBody>
    </Card>
  </div>
);
