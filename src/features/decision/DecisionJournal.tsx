import { Card, CardBody } from "@/components/data/Card";
import { StatCell } from "@/components/data/StatCell";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { DataTable, type Column } from "@/components/data/DataTable";
import { Num } from "@/components/ui/Num";
import { Badge } from "@/components/ui/Badge";
import { SourceBadge } from "@/components/data/SourceBadge";
import { useDecisionJournal } from "@/api/hooks/decision";
import type { DecisionJournalRow } from "@/api/schemas/decision";
import { labelOf, TRADE_PLAN_STATUS_LABELS, TRADE_SIDE_LABELS } from "@/lib/enumLabels";
import { isBuy } from "@/lib/semantics";

// 胜负优先看已实现盈亏符号;无 pnl 时退回文案(排除「未/亏/不」负向前缀,避免「未达标」误判为达标)。
export const isWin = (r: DecisionJournalRow) => {
  if (r.realized_pnl != null) return r.realized_pnl > 0;
  const t = `${r.result ?? ""} ${r.verdict ?? ""}`;
  return !/未|亏|loss|不/i.test(t) && /盈|win|跑赢|达标/i.test(t);
};
// 依从判定排除「未/不」前缀(「未依从」不能被 /依从/ 命中)。
export const isCompliant = (r: DecisionJournalRow) => {
  const c = r.compliance ?? "";
  return !/未|不|no/i.test(c) && /依从|遵守|followed|yes|是/i.test(c);
};

/** decJournal(PAGESPEC §3 `.dc 499`):KPI 5 格(真数据聚合)+ 日志表「当初理由 vs 实际结果」。 */
export function DecisionJournal() {
  const q = useDecisionJournal();
  const columns: Column<DecisionJournalRow>[] = [
    { key: "date", header: "日期", width: "1fr", render: (r) => <span className="text-secondary">{r.date ?? "—"}</span> },
    { key: "name", header: "标的", width: "1.4fr", render: (r) => <span className="truncate text-primary">{r.stock_name ?? r.ts_code ?? "—"}</span> },
    { key: "dir", header: "方向", width: "0.8fr", render: (r) => (r.direction ? <Badge tone={isBuy(r.direction) ? "bull" : "bear"}>{labelOf(TRADE_SIDE_LABELS, r.direction)}</Badge> : <span>—</span>) },
    { key: "plan", header: "计划价", width: "1fr", align: "right", render: (r) => <Num value={r.plan_price ?? null} kind="price" /> },
    { key: "pnl", header: "已实现盈亏", width: "1.1fr", align: "right", render: (r) => <Num value={r.realized_pnl ?? null} kind="price" tone="auto" /> },
    // 批7:拆列——结果% ← realized_pnl_ratio(无独立 verdict)/ 状态 ← status(无独立 compliance)。
    { key: "result", header: "结果%", width: "0.9fr", align: "right", render: (r) => <Num value={r.realized_pnl_ratio ?? null} kind="pct" pctMode="ratio" tone="auto" /> },
    { key: "status", header: "状态", width: "0.9fr", render: (r) => (r.status ? <Badge tone="neutral">{labelOf(TRADE_PLAN_STATUS_LABELS, r.status)}</Badge> : <span className="text-meta">—</span>) },
  ];

  return (
    // FE-P1-2-FIX2:容器 min-height=skeletonHeight——loading/空态/短表落地三态同高(真核钉死 CLS 元凶=空态收缩·非落地扩张)。
    <div className="flex flex-col gap-sp-3" style={{ minHeight: 420 }}>
      <DataBlock query={q} skeletonHeight={420} isEmpty={(d) => d.recent.length === 0} empty={<div className="flex flex-1 items-center justify-center"><EmptyState title="暂无决策日志" description="确认执行后按 T+N 回填" /></div>} errorMessage="决策日志读取失败">
        {(d) => {
          // 批7 KPI 优先用后端 summary 真字段(advice_win_rate/adoption_rate/…);缺字段回退 recent[] 聚合。sub 副行后端无 → 诚实不显。
          const rows = d.recent;
          const s = d.summary;
          const pm = (v?: number | null) => (v != null && Math.abs(v) <= 1 ? "ratio" : "percent");
          const n = s?.total_plans ?? s?.count ?? rows.length;
          const winRate = s?.advice_win_rate ?? s?.win_rate ?? (rows.length ? (rows.filter(isWin).length / rows.length) * 100 : null);
          const filledN = s?.filled_plans ?? null;
          const totalPnl = s?.total_realized_pnl ?? null;
          const avgPnl = s?.avg_realized_pnl ?? s?.avg_pnl ?? null;
          const adoptRate = s?.adoption_rate ?? s?.compliance_rate ?? (rows.length ? (rows.filter(isCompliant).length / rows.length) * 100 : null);
          return (
            <>
              <Card elev={0}>
                <CardBody className="grid grid-cols-2 gap-sp-4 sm:grid-cols-3 lg:grid-cols-5">
                  <StatCell label="决策数" value={<Num value={n} kind="int" />} />
                  <StatCell label="建议胜率" value={<Num value={winRate} kind="pct" pctMode={pm(winRate)} signed={false} />} />
                  <StatCell label="已实现盈亏总额" value={<Num value={totalPnl} kind="price" tone="auto" sig />} sub={<span className="text-xs text-meta">仅 {labelOf(TRADE_PLAN_STATUS_LABELS, "FILLED")}{filledN != null ? ` · ${filledN} 笔` : ""}</span>} />
                  <StatCell label="平均已实现盈亏" value={<Num value={avgPnl} kind="price" tone="auto" sig />} sub={<span className="text-xs text-meta">均值 · 仅 {labelOf(TRADE_PLAN_STATUS_LABELS, "FILLED")}</span>} />
                  <StatCell label="采纳率" value={<Num value={adoptRate} kind="pct" pctMode={pm(adoptRate)} signed={false} />} />
                </CardBody>
              </Card>
              <Card>
                <CardBody className="py-sp-1">
                  <div className="mb-sp-2 flex items-center justify-between">
                    <span className="text-xs text-meta">当初理由 vs 实际结果 · 已实现盈亏含费税口径</span>
                    <SourceBadge label="决策日志" endpoint="/decision-journal" />
                  </div>
                  <DataTable columns={columns} rows={rows} rowKey={(r, i) => `${r.id ?? i}`} maxHeight={420} />
                </CardBody>
              </Card>
            </>
          );
        }}
      </DataBlock>
    </div>
  );
}
