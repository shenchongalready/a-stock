import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { WorkbenchView } from "./TodayTodo";
import { mapGroupsToSlots } from "./workbench";
import { actionQueueGroupedFixture } from "@/api/msw/today-fixtures";

/**
 * FE-3 今日工作台(S2 K-3 服务端分组):四组槽真 count + top1 预览。
 * 有数据态覆盖 actionable 分流:VERIFY 伪 item(无 ack/resolve,直达个股)vs 真 item(确认/完成钮,ACKED 灰确认)。
 */
const noop = () => undefined;

const Wrap = ({ children }: { children: React.ReactNode }) => (
  <div className="max-w-xl">
    <Card>
      <SectionHeader title="今日工作台" />
      <CardBody className="py-sp-1">{children}</CardBody>
    </Card>
  </div>
);

/** K-3 五键 fixture → 四槽:VERIFY 5(伪 item 无按钮)/REPORT 1/EVENT+ALERT 合并 3/REVIEW 0。 */
export const GroupsWithData = () => (
  <Wrap>
    <WorkbenchView slots={mapGroupsToSlots(actionQueueGroupedFixture.groups)} onGo={noop} onAck={noop} onResolve={noop} />
  </Wrap>
);

/** 全空:四组真 0 计数 + 「今日无此类待办」(服务端已回、真·无待办;非「待后端」占位)。 */
export const EmptyGroups = () => (
  <Wrap>
    <WorkbenchView slots={mapGroupsToSlots([])} onGo={noop} onAck={noop} onResolve={noop} />
  </Wrap>
);
