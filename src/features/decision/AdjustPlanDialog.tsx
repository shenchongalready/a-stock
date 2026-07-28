import { useState } from "react";
import { Link2, Save } from "lucide-react";
import { Dialog } from "@/components/ui/Dialog";
import { Button } from "@/components/ui/Button";
import { Field, Input } from "@/components/ui/Input";
import { useUpdateTradePlan, useLinkTrade } from "@/api/hooks/decision";
import { getTradePlanCapabilities, type TradePlan } from "@/api/schemas/decision";
import { labelOf, TRADE_PLAN_STATUS_LABELS, TRADE_SIDE_LABELS } from "@/lib/enumLabels";
import { parseAdjustTradePlanForm, type TradePlanFormErrors } from "./tradePlanFormModel";
import { TradePlanFieldErrors } from "./TradePlanPriceFields";

function TradeLinkFields({ enabled, tradeId, pending, onTradeIdChange, onLink }: {
  enabled: boolean; tradeId: string; pending: boolean;
  onTradeIdChange: (value: string) => void; onLink: () => void;
}) {
  if (!enabled) return null;
  return (
    <div className="flex flex-col gap-sp-2 border-t border-hairline pt-sp-3">
      <span className="text-xs font-semibold text-secondary">成交回填(已有券商成交时)</span>
      <div className="flex items-end gap-sp-2">
        <Field label="成交记录 ID(trade_id)" className="flex-1">
          <Input type="number" inputMode="numeric" value={tradeId} onChange={(e) => onTradeIdChange(e.target.value)} className="num tabular-nums" />
        </Field>
        <Button variant="secondary" size="sm" disabled={pending || tradeId === ""} onClick={onLink}>
          <Link2 size={14} aria-hidden /> {pending ? "回填中…" : "关联成交"}
        </Button>
      </div>
      <p className="text-[11px] text-meta">服务端按累计成交推进状态：部分成交时保持“部分成交”，累计完成才为已成交；此处不产生任何真实交易。</p>
    </div>
  );
}

/**
 * FE-F101 ②计划调整:PATCH /trade-plans/{id}(★字段名 plan_price/stop_loss_price/
 * take_profit_price·≠ confirm 的 price·K-6 踩过的坑)+ 成交回填区(POST link-trade
 * {trade_id} → QUEUED|FILLED·K-23 累计语义)。只发有值字段(镜像后端 exclude_unset)。
 */
export function AdjustPlanDialog({ plan, open, onOpenChange }: { plan: TradePlan; open: boolean; onOpenChange: (o: boolean) => void }) {
  const update = useUpdateTradePlan();
  const link = useLinkTrade();
  const [price, setPrice] = useState(plan.plan_price != null ? String(plan.plan_price) : "");
  const [stop, setStop] = useState(plan.stop_loss_price != null ? String(plan.stop_loss_price) : "");
  const [target, setTarget] = useState(plan.take_profit_price != null ? String(plan.take_profit_price) : "");
  const [rationale, setRationale] = useState(plan.rationale ?? "");
  const [tradeId, setTradeId] = useState("");
  const [errors, setErrors] = useState<TradePlanFormErrors>({});
  const actions = getTradePlanCapabilities(plan.status);
  const handleOpenChange = (nextOpen: boolean) => {
    if (!nextOpen) setErrors({});
    onOpenChange(nextOpen);
  };

  const save = () => {
    const parsed = parseAdjustTradePlanForm({ price, stop, target });
    if (!parsed.success) {
      setErrors(parsed.errors);
      return;
    }
    setErrors({});
    const patch: Parameters<typeof update.mutate>[0]["patch"] = { ...parsed.data };
    if (rationale !== (plan.rationale ?? "")) patch.rationale = rationale === "" ? null : rationale;
    update.mutate({ id: plan.id, currentStatus: plan.status, patch }, { onSuccess: () => handleOpenChange(false) });
  };

  const linkTrade = () => {
    const n = Number(tradeId);
    if (!Number.isInteger(n) || n <= 0) return;
    link.mutate({ id: plan.id, currentStatus: plan.status, trade_id: n }, { onSuccess: () => handleOpenChange(false) });
  };

  return (
    <Dialog
      open={open}
      onOpenChange={handleOpenChange}
      title={`调整计划 · ${plan.stock_name ?? plan.ts_code ?? ""}`}
      description={`${labelOf(TRADE_SIDE_LABELS, plan.direction)} ${plan.ts_code ?? ""} · 状态 ${labelOf(TRADE_PLAN_STATUS_LABELS, plan.status)}`}
      footer={
        <>
          <Button variant="secondary" size="sm" onClick={() => handleOpenChange(false)}>
            取消
          </Button>
          <Button variant="primary" size="sm" disabled={update.isPending} onClick={save}>
            <Save size={14} aria-hidden /> {update.isPending ? "保存中…" : "保存调整"}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-sp-3">
        <div className="grid grid-cols-3 gap-sp-3">
          <Field label="计划价">
            <Input type="number" inputMode="decimal" value={price} onChange={(e) => setPrice(e.target.value)} className="num tabular-nums" />
          </Field>
          <Field label="止损价">
            <Input type="number" inputMode="decimal" value={stop} onChange={(e) => setStop(e.target.value)} className="num tabular-nums" />
          </Field>
          <Field label="目标价">
            <Input type="number" inputMode="decimal" value={target} onChange={(e) => setTarget(e.target.value)} className="num tabular-nums" />
          </Field>
        </div>
        <Field label="理由(可空)">
          <Input value={rationale} onChange={(e) => setRationale(e.target.value)} />
        </Field>
        <TradePlanFieldErrors errors={errors} />
        <TradeLinkFields
          enabled={actions.canLinkTrade} tradeId={tradeId} pending={link.isPending}
          onTradeIdChange={setTradeId} onLink={linkTrade}
        />
      </div>
    </Dialog>
  );
}
