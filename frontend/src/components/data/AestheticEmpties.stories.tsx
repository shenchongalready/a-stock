import { EmptyState } from "@/components/ui/DataBlock";
import { Button } from "@/components/ui/Button";
import { WifiOff } from "lucide-react";
import { VerdictReport } from "./VerdictReport";
import { SourceText } from "./SourceText";
import type { ReportDetail } from "@/api/schemas/reports";

/** A3-2 fixture:2 段有内容 + 3 段缺口 → 聚合单空态(不逐段渲 3 行)。 */
const gapReport = {
  id: 1,
  title: "贵州茅台 · 九段研判(降级示例)",
  report_type: "stock_analysis",
  status: "done",
  confidence: 0.62,
  model: "claude-opus",
  generated_at: "2026-07-10T08:00:00",
  content_markdown: "",
  missing_sections: ["资金面", "行业对标", "事件驱动"],
  sections: [
    { key: "s1", title: "核心结论", status: "done", missing_reason: null, content: "买入观察。", citations: [], confidence: null },
    { key: "s2", title: "基本面", status: "done", missing_reason: null, content: "营收稳健。", citations: [], confidence: null },
    { key: "s3", title: "资金面", status: "missing", missing_reason: "资金流上游降级", content: null, citations: [], confidence: null },
    { key: "s4", title: "行业对标", status: "missing", missing_reason: "对标数据不足", content: null, citations: [], confidence: null },
    { key: "s5", title: "事件驱动", status: "missing", missing_reason: "资金流上游降级", content: null, citations: [], confidence: null },
  ],
  sector_digests: [],
} as unknown as ReportDetail;

/** A2/A3/A4 展板:来源灰码 fallback + 分时空态行动 + 九段缺口聚合 + 选股示例 chips + hero 源说明。 */
export const AestheticEmpties = () => (
  <div className="flex w-[640px] flex-col gap-sp-4 bg-page p-sp-4">
    <section className="rounded-card border border-line bg-card p-sp-3">
      <p className="mb-sp-2 text-xs font-semibold text-secondary">A2 · 来源词表(已知中文 / 未知灰码 / 媒体名直渲)</p>
      <div className="flex items-center gap-sp-3 text-xs">
        <SourceText value="targeted_fetch" />
        <SourceText value="symbol_header" />
        <SourceText value="TEST" />
        <SourceText value="上海证券报" />
      </div>
    </section>

    <section className="rounded-card border border-line bg-card p-sp-3">
      <p className="mb-sp-2 text-xs font-semibold text-secondary">A3 · 分时空态(行动 + 数据源态说明)</p>
      <EmptyState
        kind="action"
        title="暂无分时数据"
        description="分时上游(sina minline / tencent minute)本时段未返回点位——盘前或源降级时常见,日 K 不受影响。"
        action={<Button variant="secondary" size="sm">切至日 K</Button>}
      />
    </section>

    <section className="rounded-card border border-line bg-card p-sp-3">
      <p className="mb-sp-2 text-xs font-semibold text-secondary">A3 · 九段缺口聚合(3 段缺口 → 单空态)</p>
      <VerdictReport report={gapReport} />
    </section>

    <section className="rounded-card border border-line bg-card p-sp-3">
      <p className="mb-sp-2 text-xs font-semibold text-secondary">A3 · 选股空态一键示例</p>
      <EmptyState
        title="输入条件解析选股"
        description="自然语言 → 候选结果"
        action={
          <div className="flex flex-wrap justify-center gap-sp-2">
            {["PE<30 且 ROE>15% 的白酒龙头", "近一月涨幅前 20 的半导体", "股息率>4% 的银行股"].map((ex) => (
              <button key={ex} type="button" className="rounded-chip border border-line px-sp-3 py-sp-1 text-xs text-secondary transition-colors hover:border-brand hover:text-brand">
                {ex}
              </button>
            ))}
          </div>
        }
      />
    </section>

    <section className="rounded-card border border-line bg-card p-sp-3">
      <p className="mb-sp-2 text-xs font-semibold text-secondary">A4 · 今日 hero 指数无数据 → 数据源状态(不摆哑元)</p>
      <div className="flex items-center gap-sp-3 rounded-card bg-dark px-sp-4 py-sp-4">
        <WifiOff size={16} className="shrink-0 text-on-dark-3" aria-hidden />
        <div className="flex min-w-0 flex-col gap-sp-1">
          <span className="text-sm text-on-dark-2">实时指数暂无数据</span>
          <span className="text-[11px] text-on-dark-3">实时行情源可能停用或非交易时段未更新;数据源状态见 运维 → 数据同步,恢复后自动续播。</span>
        </div>
        <span className="ml-auto shrink-0 text-[11px] text-on-dark-3">查看数据源 ›</span>
      </div>
    </section>
  </div>
);
