import { Database } from "lucide-react";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { StatCell } from "@/components/data/StatCell";
import { DataBlock } from "@/components/ui/DataBlock";
import { Num } from "@/components/ui/Num";
import { Badge } from "@/components/ui/Badge";
import { SourceBadge } from "@/components/data/SourceBadge";
import { useTushareConfig } from "@/api/hooks/ops";
import { StatusLight } from "./opsStatus";

/** Ops 仅保留 ADMIN 系统数据源；个人 LLM Profile/会话已迁至 /settings。 */
export function OpsSettings() {
  const tushare = useTushareConfig();

  return (
    <Card>
        <SectionHeader title={<span className="flex items-center gap-sp-2"><Database size={15} aria-hidden />系统 Tushare 数据源</span>} meta={<SourceBadge label="管理员系统配置" endpoint="/config/system/tushare" />} />
        <CardBody>
          <DataBlock query={tushare} skeletonHeight={120} errorMessage="Tushare 配置读取失败">
            {(t) => (
              <div className="grid grid-cols-2 gap-sp-4 sm:grid-cols-4">
                <StatCell label="名称" value={<span className="text-sm text-primary">{t.display_name ?? "Tushare"}</span>} />
                <StatCell label="速率(次/分)" value={<Num value={t.rate_per_minute ?? null} kind="int" />} />
                <StatCell label="Token" value={<span className="num text-sm text-secondary">{t.has_token ? t.token_mask ?? "已配置" : "未配置"}</span>} />
                <StatCell label="状态" value={<span className="flex flex-col gap-sp-1"><Badge tone={t.enabled ? "live" : "neutral"}>{t.enabled ? "已启用" : "停用"}</Badge>{t.test_status ? <StatusLight status={t.test_status} /> : null}</span>} />
              </div>
            )}
          </DataBlock>
        </CardBody>
      </Card>
  );
}
