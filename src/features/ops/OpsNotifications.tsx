import { Send } from "lucide-react";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { DataTable, type Column } from "@/components/data/DataTable";
import { Badge } from "@/components/ui/Badge";
import { SourceBadge } from "@/components/data/SourceBadge";
import { useNotificationChannels, useNotificationHistory, useTestNotification } from "@/api/hooks/ops";
import type { NotificationChannel, NotificationLog } from "@/api/schemas/ops";
import { StatusLight } from "./opsStatus";
import { OpsConfirmButton } from "./OpsConfirmButton";

/** 通知(PAGESPEC §8 · 批9):渠道配置 + 发送记录(/notifications/logs)+ 测试推送(写动作确认)。 */
export function OpsNotifications() {
  const channels = useNotificationChannels();
  const history = useNotificationHistory();
  const test = useTestNotification();
  // R2 ④:logs status 真值域词表(OK=正常投递/UNKNOWN_CHANNEL=渠道未注册/DISABLED=渠道未配置)。
const NOTIFY_LOG_STATUS: Record<string, { label: string; tone: "live" | "warn" | "neutral" }> = {
  OK: { label: "正常", tone: "live" },
  UNKNOWN_CHANNEL: { label: "渠道未注册", tone: "warn" },
  DISABLED: { label: "渠道未配置", tone: "neutral" },
};

const channelCols: Column<NotificationChannel>[] = [
    { key: "channel", header: "渠道", width: "1.4fr", render: (r) => <span className="truncate text-primary">{r.channel ?? "—"}</span> },
    { key: "target", header: "目标", width: "2fr", render: (r) => <span className="truncate text-secondary">{r.target ?? "—"}</span> },
    // MSW-MIRROR ③+R2 顺清:channels 真形无 status 字段,启用态=后端全部信号(重复列已并一)。
    { key: "enabled", header: "启用", width: "0.8fr", render: (r) => <Badge tone={r.enabled ? "live" : "neutral"}>{r.enabled ? "已启用" : "停用"}</Badge> },
  ];
  const histCols: Column<NotificationLog>[] = [
    { key: "time", header: "时间", width: "1.4fr", render: (r) => <span className="text-secondary">{r.created_at ?? r.sent_at ?? "—"}</span> },
    { key: "channel", header: "渠道", width: "1fr", render: (r) => <span className="text-secondary">{r.channel ?? "—"}</span> },
    { key: "title", header: "标题", width: "2.2fr", render: (r) => <span className="truncate text-primary">{r.title ?? r.target ?? "—"}</span> },
    // R2 ④:status 真值域 OK/UNKNOWN_CHANNEL/DISABLED(Codex 真核);error_message 优先;未知值回退 StatusLight。
    { key: "status", header: "状态", width: "1.2fr", render: (r) => {
      if (r.error_message) return <span className="truncate text-bull-text" title={r.error_message}>{r.error_message}</span>;
      const meta = r.status ? NOTIFY_LOG_STATUS[r.status] : undefined;
      return meta ? <Badge tone={meta.tone}>{meta.label}</Badge> : <StatusLight status={r.status} />;
    } },
  ];
  return (
    <div className="flex flex-col gap-sp-3">
      <Card>
        <SectionHeader
          title="通知渠道"
          meta={<SourceBadge label="渠道" endpoint="/notifications/channels" />}
          action={
            <OpsConfirmButton
              label="测试推送"
              icon={<Send size={12} aria-hidden />}
              title="发送测试推送"
              description="向已启用渠道发送一条测试通知(POST /notifications/test),确认发起?"
              confirmText="确认发送"
              pending={test.isPending}
              onConfirm={() => test.mutate(undefined)}
            />
          }
        />
        <CardBody className="py-sp-1">
          <DataBlock query={channels} skeletonHeight={240} isEmpty={(d) => d.length === 0} empty={<EmptyState title="暂无渠道" />} errorMessage="渠道读取失败">
            {(rows) => <DataTable columns={channelCols} rows={rows} rowKey={(r, i) => `${r.id ?? r.channel ?? i}`} maxHeight={240} />}
          </DataBlock>
        </CardBody>
      </Card>
      <Card>
        <SectionHeader title="发送记录" meta={<SourceBadge label="发送记录" endpoint="/notifications/logs" />} />
        <CardBody className="py-sp-1">
          <DataBlock query={history} skeletonHeight={300} isEmpty={(d) => d.length === 0} empty={<EmptyState title="暂无发送记录" />} errorMessage="发送记录读取失败">
            {(rows) => <DataTable columns={histCols} rows={rows} rowKey={(r, i) => `${r.id ?? i}`} maxHeight={360} />}
          </DataBlock>
        </CardBody>
      </Card>
    </div>
  );
}
