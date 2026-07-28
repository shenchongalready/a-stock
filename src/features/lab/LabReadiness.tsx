import { RefreshCw, Wrench } from "lucide-react";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { DataTable, type Column } from "@/components/data/DataTable";
import { Num } from "@/components/ui/Num";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { SourceBadge } from "@/components/data/SourceBadge";
import { useReportReadinessScan, useRepairReadiness, type ReadinessPollingOptions } from "@/api/hooks/readiness";
import type { ReadinessRow } from "@/api/schemas/reportReadiness";
import { Meter } from "@/components/ui/Meter";

const gradeTone = (g?: string | null) => (g?.toUpperCase() === "PENDING" ? "info" : /A/i.test(g ?? "") ? "bull" : /C|D|F/i.test(g ?? "") ? "bear" : "info");
// 就绪分 → 进度条色(A 段红/涨、C-D 绿/跌沿用护栏语义:高分=好=bull 红,低分=bear 绿)。
const scoreColor = (g?: string | null) => (g?.toUpperCase() === "PENDING" ? "var(--info)" : /A/i.test(g ?? "") ? "var(--bull)" : /C|D|F/i.test(g ?? "") ? "var(--bear)" : "var(--warn)");
/** score 归一到 0-100(≤1 视为 ratio)。 */
const scorePct = (v?: number | null) => (v == null ? null : Math.max(0, Math.min(100, v <= 1 ? v * 100 : v)));
const READINESS_KEY_LABELS: Readonly<Record<string, string>> = {
  daily_quotes: "日线行情",
  daily_basic: "每日基本面",
  adj_factors: "复权因子",
  financial_indicators: "财务指标",
  income_statements: "利润表",
  balance_sheets: "资产负债表",
  cashflow_statements: "现金流量表",
  missing_factors: "缺失因子",
  event_samples: "事件样本",
  announcement_insights: "公告洞察",
};
export const readinessKeyLabel = (key: string) => READINESS_KEY_LABELS[key] ?? key;

/** labReadiness(PAGESPEC §7 `.dc 866`):报告就绪度扫描表 + 一键修复(只调后端 recommended_actions)。 */
export function LabReadiness({ pollingOptions }: { pollingOptions?: ReadinessPollingOptions } = {}) {
  const q = useReportReadinessScan(undefined, pollingOptions);
  const repair = useRepairReadiness();
  const columns: Column<ReadinessRow>[] = [
    { key: "name", header: "标的", width: "1.1fr", render: (r) => <Num value={r.ts_code} kind="code" className="text-primary" /> },
    { key: "grade", header: "评级", width: "0.8fr", render: (r) => (r.grade ? <Badge tone={gradeTone(r.grade)}>{r.grade}</Badge> : <span>—</span>) },
    {
      key: "score",
      header: "就绪分",
      width: "1.3fr",
      render: (r) => {
        const pct = scorePct(r.score);
        return (
          <span className="flex items-center gap-sp-2">
            <Meter value={pct} fillStyle={{ background: scoreColor(r.grade) }} className="h-1.5 min-w-[52px] flex-1 rounded-full" aria-label="就绪评分" />
            <Num value={r.score ?? null} kind="plain" className="w-9 text-right text-xs" />
          </span>
        );
      },
    },
    {
      key: "note",
      header: "说明",
      width: "2.4fr",
      render: (r) =>
        r.status === "pending" ? (
          <span className="text-info">因子快照生成中</span>
        ) : r.can_generate ? (
          <span className="text-bull-text">可生成</span>
        ) : (
          <span className="truncate text-secondary">{r.blocking_keys[0] ? readinessKeyLabel(r.blocking_keys[0]) : `${r.blocking_count} 项阻塞 · ${r.warning_count} 项警告`}</span>
        ),
    },
    {
      key: "fix",
      header: "",
      width: "0.9fr",
      align: "right",
      render: (r) =>
        r.recommended_action_keys.length > 0 ? (
          <Button variant="secondary" size="sm" disabled={repair.isPending || r.status === "pending"} onClick={() => repair.mutate({ ts_codes: [r.ts_code] })}>
            <Wrench size={12} aria-hidden /> 修复
          </Button>
        ) : null,
    },
  ];
  return (
    <Card elev={2} className="shadow-elev-focus">
      <SectionHeader title="报告就绪度" meta={<span className="text-xs text-meta">研判前数据缺口体检</span>} action={<SourceBadge label="就绪度扫描" endpoint="/analytics/report-readiness/scan" />} />
      <CardBody className="py-sp-1">
        <DataBlock query={q} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title="暂无就绪度数据" />} errorMessage="就绪度读取失败">
          {(d) => (
            <>
              {q.pendingPollingStopped ? (
                <div role="status" className="mb-sp-2 flex flex-wrap items-center justify-between gap-sp-2 rounded-chip bg-sunken px-sp-3 py-sp-2 text-xs text-secondary">
                  <span>快照仍在生成 · 已暂停自动轮询</span>
                  <Button variant="secondary" size="sm" onClick={() => void q.restartPendingPolling()}>
                    <RefreshCw size={12} aria-hidden /> 手动刷新
                  </Button>
                </div>
              ) : null}
              <p className="mb-sp-2 text-xs text-meta">
                共 {d.summary.count} · 可生成 {d.summary.ready} · 阻塞 {d.summary.blocked};一键修复只按后端 recommended_action_keys。
              </p>
              <DataTable columns={columns} rows={d.items} rowKey={(r) => r.ts_code} maxHeight={440} />
            </>
          )}
        </DataBlock>
      </CardBody>
    </Card>
  );
}
