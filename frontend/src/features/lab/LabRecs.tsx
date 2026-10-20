import { useState } from "react";
import { RefreshCw } from "lucide-react";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { StatCell } from "@/components/data/StatCell";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { DataTable, type Column } from "@/components/data/DataTable";
import { Num, priceTone } from "@/components/ui/Num";
import { Badge, type BadgeTone } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { SourceBadge } from "@/components/data/SourceBadge";
import { isAdminRole, useRecommendations, useRecommendationStats, useEvaluateRecommendations } from "@/api/hooks/research";
import { useStageByCode } from "@/api/hooks/watchlist";
import { LifecycleBadge } from "@/components/data/LifecycleBadge";
import type { RecommendationRow } from "@/api/schemas/research";
import { useAuth } from "@/app/auth";

export function recommendationActionTone(action?: string | null): BadgeTone {
  const normalized = (action ?? "").trim().toUpperCase();
  if (normalized === "BUY") return "bull";
  if (normalized === "SELL" || normalized === "REDUCE") return "bear";
  return "neutral";
}

export const recommendationStatusTone = (status?: string | null): BadgeTone =>
  (status ?? "").trim().toUpperCase() === "OPEN" ? "info" : "neutral";

/** labRecs(PAGESPEC §7 `.dc 745`):左 建议追踪表 | 右统计(建议→评估回填→胜率)。FE-4:标的列挂生命周期徽标(只读)。 */
export function LabRecs() {
  const { role } = useAuth();
  const canEvaluate = isAdminRole(role);
  const recs = useRecommendations({ limit: 50 });
  const stats = useRecommendationStats();
  // R1-07:rationale 点行展开(schema 已带、视图层曾丢失;再点收起)。
  const [openId, setOpenId] = useState<string | null>(null);
  const evaluate = useEvaluateRecommendations(role);
  const stages = useStageByCode();
  const columns: Column<RecommendationRow>[] = [
    { key: "date", header: "日期", width: "1.2fr", render: (r) => <span className="text-secondary">{r.recommended_at?.slice(0, 10) ?? "—"}</span> },
    {
      key: "name",
      header: "标的",
      width: "1.3fr",
      render: (r) => (
        <span className="flex items-center gap-sp-1">
          <Num value={r.ts_code} kind="code" className="text-primary" />
          {r.ts_code ? <LifecycleBadge stage={stages.get(r.ts_code)} /> : null}
        </span>
      ),
    },
    { key: "action", header: "动作", width: "0.8fr", render: (r) => <Badge tone={recommendationActionTone(r.action)}>{r.action}</Badge> },
    { key: "ref", header: "参考价", width: "1fr", align: "right", render: (r) => <Num value={r.reference_price ?? null} kind="price" /> },
    { key: "ret", header: "收益", width: "1fr", align: "right", render: (r) => <Num value={r.actual_return ?? null} kind="pct" pctMode="ratio" tone={priceTone(r.actual_return)} /> },
    { key: "status", header: "状态", width: "0.9fr", render: (r) => <Badge tone={recommendationStatusTone(r.status)}>{r.status}</Badge> },
  ];
  return (
    <div className="grid grid-cols-1 gap-sp-3 lg:grid-cols-[1.7fr_1fr]">
      <Card>
        <SectionHeader title="AI 建议追踪" meta={<span className="text-xs text-meta">建议 → 评估 → 胜率</span>} action={<SourceBadge label="建议" endpoint="/recommendations" />} />
        <CardBody className="py-sp-1">
          <DataBlock query={recs} isEmpty={(d) => d.length === 0} empty={<EmptyState title="暂无建议" />} errorMessage="建议读取失败">
            {(rows) => {
              const open = openId != null ? rows.find((r) => String(r.id) === openId) : undefined;
              return (
                <>
                  <DataTable
                    columns={columns}
                    rows={rows}
                    rowKey={(r) => String(r.id)}
                    maxHeight={480}
                    onRowClick={(r) => setOpenId((cur) => (cur === String(r.id) ? null : String(r.id)))}
                  />
                  {open?.rationale ? (
                    <div className="mt-sp-2 rounded-card bg-sunken px-sp-3 py-sp-2 text-xs leading-relaxed text-secondary">
                      <span className="text-meta">理由 · {open.ts_code ?? "—"}:</span>
                      {open.rationale}
                    </div>
                  ) : null}
                </>
              );
            }}
          </DataBlock>
        </CardBody>
      </Card>

      <Card>
        <SectionHeader title="建议表现" />
        <CardBody className="flex flex-col gap-sp-4">
          <DataBlock query={stats} errorMessage="统计读取失败">
            {(s) => (
              <div className="grid grid-cols-2 gap-sp-4">
                <StatCell label="已评估" value={<Num value={s.evaluated} kind="int" />} />
                <StatCell label="胜率" value={<Num value={s.win_rate != null ? s.win_rate * 100 : null} kind="pct" pctMode="percent" signed={false} />} />
                <StatCell label="原始收益(未按方向调整)" value={<Num value={s.avg_return != null ? s.avg_return * 100 : null} kind="pct" pctMode="percent" tone="auto" sig />} />
                <StatCell label="成功" value={<Num value={s.success} kind="int" />} />
              </div>
            )}
          </DataBlock>
          {canEvaluate ? (
            <Button variant="primary" size="sm" disabled={evaluate.isPending} onClick={() => evaluate.mutate(undefined)}>
              <RefreshCw size={14} aria-hidden /> {evaluate.isPending ? "评估中…" : "评估回填"}
            </Button>
          ) : null}
        </CardBody>
      </Card>
    </div>
  );
}
