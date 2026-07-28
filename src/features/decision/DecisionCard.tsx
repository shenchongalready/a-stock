import { useState } from "react";
import { Card, CardBody } from "@/components/data/Card";
import { StatCell } from "@/components/data/StatCell";
import { Num, priceTone } from "@/components/ui/Num";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { ConfidenceMeter } from "@/components/data/ConfidenceMeter";
import { CitationChip } from "@/components/data/CitationChip";
import { useQuote } from "@/api/quote-center";
import { getTradePlanCapabilities, type TradePlan } from "@/api/schemas/decision";
import { ConfirmExecuteDialog } from "./ConfirmExecuteDialog";
import { AdjustPlanDialog } from "./AdjustPlanDialog";
import { isBuy, toRatio } from "@/lib/semantics";
import { labelOf, TRADE_PLAN_STATUS_LABELS, TRADE_SIDE_LABELS } from "@/lib/enumLabels";

const STATUS_TONE: Record<string, "neutral" | "bull" | "bear" | "info" | "brand"> = {
  DRAFT: "neutral",
  ACTIVE: "brand",
  QUEUED: "info",
  FILLED: "bull",
  EXPIRED: "neutral",
  ABANDONED: "bear",
};

/** 置信 → 0–1 ratio(后端可能 0–1 或 0–100)。 */

/**
 * 决策卡(PAGESPEC §3 `decCards` 450,共享件):名称/代码/状态/方向/目标仓位/计划价·现价·止损·目标/
 * 理由/置信/引用 + 确认执行(走二次确认弹窗·仅模拟)+ 调整。现价用 useQuote、按涨跌方向染色(P2-FIX-1 口径)。
 */
export function DecisionCard({ plan }: { plan: TradePlan }) {
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [adjustOpen, setAdjustOpen] = useState(false);
  const q = useQuote(plan.ts_code ?? undefined);
  const actions = getTradePlanCapabilities(plan.status);
  const directionLabel = labelOf(TRADE_SIDE_LABELS, plan.direction);
  const statusLabel = labelOf(TRADE_PLAN_STATUS_LABELS, plan.status);

  return (
    <Card className="flex flex-col">
      <CardBody className="flex flex-1 flex-col gap-sp-3">
        {/* 头:名称/代码 + 状态 + 方向 */}
        <div className="flex items-start justify-between gap-sp-2">
          <div className="min-w-0">
            <div className="truncate text-sm font-semibold text-primary">{plan.stock_name ?? plan.ts_code ?? "—"}</div>
            <Num value={plan.ts_code ?? null} kind="code" className="text-[11px] text-meta" />
          </div>
          <div className="flex shrink-0 items-center gap-sp-1">
            {plan.direction ? <Badge tone={isBuy(plan.direction) ? "bull" : "bear"}><span title={plan.direction}>{directionLabel}</span></Badge> : null}
            <Badge tone={STATUS_TONE[plan.status] ?? "neutral"}><span title={plan.status}>{statusLabel}</span></Badge>
          </div>
        </div>

        {/* 价格 4 格 + 目标仓位 */}
        <div className="grid grid-cols-2 gap-sp-3 rounded-card bg-sunken p-sp-3 sm:grid-cols-4">
          <StatCell label="计划价" value={<Num value={plan.plan_price ?? null} kind="price" className="text-sm" />} />
          <StatCell label="现价" value={<Num value={q?.price ?? null} kind="price" tone={priceTone(q?.pct_chg)} className="text-sm" />} />
          <StatCell label="止损" value={<Num value={plan.stop_loss_price ?? null} kind="price" tone="bear" className="text-sm" />} />
          <StatCell label="目标" value={<Num value={plan.take_profit_price ?? null} kind="price" tone="bull" className="text-sm" />} />
        </div>
        {/* R1-01:目标仓位 = position_pct 单源;target_weight 死回退移除(Codex 证实真后端不返)。 */}
        {plan.position_pct != null ? (
          <div className="flex items-center gap-sp-2 text-xs text-meta">
            目标仓位 <Num value={plan.position_pct} kind="pct" pctMode="ratio" className="text-secondary" />
          </div>
        ) : null}

        {/* 理由 + 置信;R1-08:无引用的 rationale 加弱标注(溯源铁律:断言可信度可见)。 */}
        {plan.rationale ? (
          <p className="line-clamp-3 text-xs text-secondary">
            {plan.rationale}
            {plan.citations.length === 0 ? <span className="text-meta">(无引用 · 仅供参考)</span> : null}
          </p>
        ) : null}
        {plan.confidence != null ? <ConfidenceMeter value={toRatio(plan.confidence)} /> : null}

        {/* 引用 chips(无引用不渲染断言) */}
        {plan.citations.length > 0 ? (
          <div className="flex flex-wrap gap-sp-1">
            {plan.citations.map((c, i) => (
              <CitationChip key={i} citation={c} />
            ))}
          </div>
        ) : null}

        {/* 动作 */}
        {actions.canConfirm || actions.canAdjust ? (
          <div className="mt-auto flex items-center gap-sp-2 pt-sp-1">
            {actions.canConfirm ? (
              <Button variant="primary" size="sm" onClick={() => setConfirmOpen(true)}>
                确认执行
              </Button>
            ) : null}
            {actions.canAdjust ? (
              <Button variant="secondary" size="sm" onClick={() => setAdjustOpen(true)}>
                调整
              </Button>
            ) : null}
          </div>
        ) : null}
      </CardBody>

      {actions.canConfirm ? <ConfirmExecuteDialog plan={plan} open={confirmOpen} onOpenChange={setConfirmOpen} /> : null}
      {actions.canAdjust ? <AdjustPlanDialog plan={plan} open={adjustOpen} onOpenChange={setAdjustOpen} /> : null}
    </Card>
  );
}
