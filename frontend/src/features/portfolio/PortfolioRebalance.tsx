import { useState } from "react";
import type { Column } from "@/components/data/DataTable";
import { Num } from "@/components/ui/Num";
import { Badge } from "@/components/ui/Badge";
import { useRebalance } from "@/api/hooks/portfolio";
import { rebalanceRowSchema } from "@/api/schemas/portfolio";
import type { z } from "zod";
import { RebalanceDetails, RebalanceSuggestionCard } from "./PortfolioRebalanceView";

type RebalRow = z.infer<typeof rebalanceRowSchema>;
const actionTone = (a?: string | null) => (/买|增|加|buy/i.test(a ?? "") ? "bull" : /卖|减|清|sell/i.test(a ?? "") ? "bear" : "neutral");

export const REBALANCE_UNAVAILABLE_KIND = {
  RISK_MODEL: "risk_model",
  LIQUIDITY: "liquidity",
  TURNOVER: "turnover",
  OTHER: "other",
} as const;
export type RebalanceUnavailableKind = (typeof REBALANCE_UNAVAILABLE_KIND)[keyof typeof REBALANCE_UNAVAILABLE_KIND];
export type RebalanceUnavailableCopy = { kind: RebalanceUnavailableKind; title: string; description: string };

/** 后端 note 真因分型；只在明确 turnover 受限时建议放宽换手上限。 */
export function rebalanceUnavailableCopy(note: unknown): RebalanceUnavailableCopy {
  const detail = typeof note === "string" && note.trim() ? note.trim() : "后端未返回具体不可用原因，请稍后重试。";
  const missingPayload = detail.match(/优化器数据不足\(([^)]*)\)/)?.[1];
  const diagnostic = missingPayload ?? detail;
  const turnoverBound = /单期换手上限内到不了位|可调高\s*turnover_max|turnover\s+(?:constraint|too small|limit|infeasible)/i.test(detail);
  if (turnoverBound) {
    return {
      kind: REBALANCE_UNAVAILABLE_KIND.TURNOVER,
      title: "当前换手约束下无可行调仓",
      description: `${detail}；可调高上限试算，或维持上限分批渐进（仅建议、不下单）。`,
    };
  }
  if (/missing_tca_liquidity|missing_liquidity|liquidity|流动性/i.test(diagnostic)) {
    return { kind: REBALANCE_UNAVAILABLE_KIND.LIQUIDITY, title: "缺少流动性数据", description: detail };
  }
  if (/missing_factor_covariance|missing_specific_risk|missing_factor_exposure|insufficient_(?:complete|neutralized)_rows|risk[_ -]?model|风险模型|因子协方差|特异风险/i.test(diagnostic)) {
    return { kind: REBALANCE_UNAVAILABLE_KIND.RISK_MODEL, title: "缺少风险模型数据", description: detail };
  }
  return { kind: REBALANCE_UNAVAILABLE_KIND.OTHER, title: "调仓建议暂不可用", description: detail };
}

/** pfRebalance(PAGESPEC §4 `.dc 1358`):优化器调仓表 + 主动暴露双向条 + TCA汇总 + 组合容量。仅建议、不下单。 */
export function PortfolioRebalance({ accountId }: { accountId?: string }) {
  // 批4:默认 turnover_max=0.2；不可用原因按后端 note 真因分型，禁一律诱导放宽换手约束。
  const [turnoverMax, setTurnoverMax] = useState(0.2);
  const q = useRebalance({ ...(accountId ? { account_id: accountId } : {}), turnover_max: turnoverMax });
  const unavailableCopy = rebalanceUnavailableCopy(q.data?.note);
  // FE-045 核记(2026-07-14):RS-5 资产轴口径变更只涉 position-suggestions 两端点(前端零消费,grep 证);
  // 本表消费 /analytics/portfolio/rebalance,其 current_weight/target_weight 口径未随 RS-5 声明变更——
  // 不贴「占总资产比」标注(未经契约确认=伪造口径);weight 列为纯 <Num> 渲染,无本地阈值/无进度条满格逻辑。
  const columns: Column<RebalRow>[] = [
    { key: "name", header: "标的", width: "1.5fr", render: (r) => <span className="truncate text-primary">{r.stock_name ?? r.ts_code ?? "—"}</span> },
    { key: "cur", header: "当前", width: "1fr", align: "right", render: (r) => <Num value={r.current_weight ?? null} kind="pct" pctMode="percent" signed={false} /> },
    { key: "tgt", header: "目标", width: "1fr", align: "right", render: (r) => <Num value={r.target_weight ?? null} kind="pct" pctMode="percent" signed={false} /> },
    { key: "diff", header: "差额", width: "1fr", align: "right", render: (r) => <Num value={r.diff ?? null} kind="pct" pctMode="percent" tone="auto" /> },
    { key: "action", header: "动作", width: "1fr", render: (r) => (r.action ? <Badge tone={actionTone(r.action)}>{r.action}</Badge> : <span>—</span>) },
  ];
  return (
    <div className="flex flex-col gap-sp-3">
      <RebalanceSuggestionCard query={q} turnover={turnoverMax} unavailable={unavailableCopy} columns={columns} onTurnover={setTurnoverMax} />
      <RebalanceDetails query={q} />
    </div>
  );
}
