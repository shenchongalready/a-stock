import type { ReactNode } from "react";
import { Loader2, Inbox, Clock, AlertTriangle, WifiOff, PieChart } from "lucide-react";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { Badge } from "@/components/ui/Badge";
import { SourceBadge } from "@/components/data/SourceBadge";
import { FreshnessBadge } from "@/components/data/FreshnessBadge";
import { ConfidenceMeter } from "@/components/data/ConfidenceMeter";
import { CitationChip } from "@/components/data/CitationChip";
import { Skeleton } from "@/components/ui/DataBlock";

/** 六态展示卡(状态语义统一)。 */
function StateCard({ icon, title, desc, body }: { icon: ReactNode; title: string; desc: string; body: ReactNode }) {
  return (
    <div className="flex flex-col gap-sp-2 rounded-card border border-line bg-card p-sp-3">
      <div className="flex items-center gap-sp-2">
        <span className="text-meta">{icon}</span>
        <span className="text-sm font-medium text-primary">{title}</span>
      </div>
      <p className="text-[11px] text-meta">{desc}</p>
      <div className="min-h-[64px] rounded-btn bg-sunken p-sp-3">{body}</div>
    </div>
  );
}

/**
 * 五态(六态)示范 + 溯源徽章展板(批9 新增,**纯前端展板**,不接端点):
 * 统一数据五态(+离线)与四类溯源徽章的视觉语汇,供设计对齐/回归参照。
 */
export function OpsShowcase() {
  const now = Date.now();
  const demoCitation = { title: "招股说明书 · 2025 年报", source: "上交所", kind: "report", url: "https://example.com/report" };
  return (
    <Card>
      {/* R1-06 裁定:保留 FE-4 样板不 DEV-gate,但补显式「示例数据」标识,杜绝把固定时间/置信/引用误认真运维数据。 */}
      <SectionHeader
        title="五态示范 · 溯源徽章"
        meta={
          <span className="flex items-center gap-sp-2">
            <Badge tone="info">示例数据</Badge>
            <span className="text-xs text-meta">纯前端展板 · 无端点 · 所有数值为固定演示值</span>
          </span>
        }
      />
      <CardBody className="flex flex-col gap-sp-4">
        <div className="grid grid-cols-1 gap-sp-3 sm:grid-cols-2 lg:grid-cols-3">
          <StateCard
            icon={<Loader2 size={14} className="animate-spin" aria-hidden />}
            title="加载中 loading"
            desc="骨架屏占位,不闪空白。"
            body={
              <div className="flex flex-col gap-sp-2">
                {/* RL-05:五态示范用真原语 <Skeleton>(手搓 pulse 退役)。 */}
                <Skeleton className="h-3 w-3/4" />
                <Skeleton className="h-3 w-1/2" />
              </div>
            }
          />
          <StateCard icon={<Inbox size={14} aria-hidden />} title="空 empty" desc="无数据时诚实占位 + 引导。" body={<p className="text-xs text-meta">暂无数据 · 待生成</p>} />
          <StateCard
            icon={<Clock size={14} aria-hidden />}
            title="陈旧 stale"
            desc="数据过期,标注新鲜度。"
            body={<div className="flex items-center gap-sp-2"><Badge tone="info">陈旧</Badge><FreshnessBadge at={now - 1000 * 60 * 60 * 26} staleMs={1000 * 60 * 60 * 12} /></div>}
          />
          <StateCard
            icon={<PieChart size={14} aria-hidden />}
            title="部分 partial"
            desc="降级:部分字段缺口。"
            body={<div className="flex items-center gap-sp-2"><Badge tone="info">降级</Badge><span className="text-xs text-meta">3/9 段缺口 · 基于部分数据</span></div>}
          />
          <StateCard
            icon={<AlertTriangle size={14} aria-hidden />}
            title="错误 error"
            desc="读取失败,可重试。"
            body={<div className="flex items-center gap-sp-2 rounded-btn bg-error-surface px-sp-2 py-sp-1 text-xs text-bull-text"><AlertTriangle size={12} aria-hidden />读取失败</div>}
          />
          <StateCard
            icon={<WifiOff size={14} aria-hidden />}
            title="离线 offline"
            desc="网络断开,显缓存 + 提示。"
            body={<div className="flex items-center gap-sp-2"><Badge tone="neutral">离线</Badge><span className="text-xs text-meta">显示最近缓存</span></div>}
          />
        </div>
        <div className="flex flex-wrap items-center gap-sp-4 rounded-card bg-sunken p-sp-3">
          <span className="text-xs text-meta">溯源徽章:</span>
          <SourceBadge label="Tushare" endpoint="/quote/realtime" />
          <FreshnessBadge at={now - 1000 * 60 * 5} />
          <span className="flex items-center gap-sp-2"><span className="text-xs text-meta">置信</span><ConfidenceMeter value={0.72} /></span>
          <CitationChip citation={demoCitation} />
        </div>
      </CardBody>
    </Card>
  );
}
