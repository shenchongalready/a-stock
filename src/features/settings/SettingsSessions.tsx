import { KeyRound } from "lucide-react";
import { useAuthSessions } from "@/api/hooks/settings";
import type { AuthSession } from "@/api/schemas/ops";
import { Badge } from "@/components/ui/Badge";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { DataTable, type Column } from "@/components/data/DataTable";
import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { SourceBadge } from "@/components/data/SourceBadge";
import { formatMinuteTime } from "@/lib/format";

const columns: Column<AuthSession>[] = [
  { key: "device", header: "设备", width: "1.8fr", render: (row) => <span className="truncate text-primary">{row.device_label ?? row.user_agent ?? "未知设备"}</span> },
  { key: "ip", header: "IP", width: "1fr", render: (row) => <span className="num text-meta">{row.ip_address ?? "—"}</span> },
  { key: "seen", header: "最近活跃", width: "1.1fr", render: (row) => <span className="num text-secondary">{formatMinuteTime(row.last_seen_at)}</span> },
  { key: "expires", header: "绝对过期", width: "1.1fr", render: (row) => <span className="num text-secondary">{formatMinuteTime(row.absolute_expires_at)}</span> },
  { key: "status", header: "状态", width: "0.7fr", render: (row) => <Badge tone={row.revoked_at ? "neutral" : "live"}>{row.revoked_at ? "已撤销" : "有效"}</Badge> },
];

export function SettingsSessions() {
  const sessions = useAuthSessions();
  return (
    <Card>
      <SectionHeader title={<span className="flex items-center gap-sp-2"><KeyRound size={15} aria-hidden />登录会话</span>} meta={<SourceBadge label="当前账户会话" endpoint="/auth/sessions" />} />
      <CardBody className="py-sp-1">
        <DataBlock query={sessions} skeletonHeight={150} isEmpty={(rows) => rows.length === 0} empty={<EmptyState title="暂无登录会话" />} errorMessage="会话读取失败">
          {(rows) => <DataTable columns={columns} rows={rows} rowKey={(row) => String(row.id)} maxHeight={280} />}
        </DataBlock>
      </CardBody>
    </Card>
  );
}
