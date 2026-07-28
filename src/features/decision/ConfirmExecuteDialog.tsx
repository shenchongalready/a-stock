import { useState } from "react";
import { Dialog } from "@/components/ui/Dialog";
import { useConfirmTradePlan, useSaveTradePlan } from "@/api/hooks/decision";
import type { TradePlan } from "@/api/schemas/decision";
import { journalWriteGate } from "./ConfirmSimulateResult";
import { ConfirmExecuteContent, ConfirmExecuteFooter } from "./ConfirmExecuteContent";
import { parseConfirmTradePlanForm, type TradePlanFormErrors } from "./tradePlanFormModel";
import { TradePlanFieldErrors } from "./TradePlanPriceFields";

/**
 * 确认执行弹窗(K-6·动作层红线):委托价/止损/目标 → 「模拟校验」(POST confirm·simulate:true·
 * **前端永不发 execute:true**,后端焊死 400)→ 渲模拟校验面 → 「写入决策日志」。
 * 两步语义已答定(FE-HANDOFF-044):confirm 纯读 advisory;写入=**独立第二步 PATCH finalize**
 * (useSaveTradePlan);**verdict=block → 写入禁用(前端 gate·journalWriteGate)、不发写请求**。
 * 仅模拟红线 banner 恒在。
 */
export function ConfirmExecuteDialog({ plan, open, onOpenChange }: { plan: TradePlan; open: boolean; onOpenChange: (o: boolean) => void }) {
  const confirm = useConfirmTradePlan();
  const save = useSaveTradePlan();
  const [price, setPrice] = useState(plan.plan_price != null ? String(plan.plan_price) : "");
  const [stop, setStop] = useState(plan.stop_loss_price != null ? String(plan.stop_loss_price) : "");
  const [target, setTarget] = useState(plan.take_profit_price != null ? String(plan.take_profit_price) : "");
  const [stale, setStale] = useState(false);
  const [errors, setErrors] = useState<TradePlanFormErrors>({});
  const result = confirm.data;
  const gateBase = journalWriteGate(result);
  const gate = stale ? { disabled: true, title: "未校验 · 请重新模拟" } : gateBase;
  const close = () => {
    confirm.reset();
    save.reset();
    setStale(false);
    setErrors({});
    onOpenChange(false);
  };
  const cancel = () => {
    setErrors({});
    onOpenChange(false);
  };

  // FE-F3 P1-06(★红线):verdict 只对「模拟时的那组参数」有效——price/stop/target 任一变更
  // 即清旧 verdict+模拟面、写入按钮回「未校验」,堵「先模拟低价通过→改高价提交」绕道。
  const bindParam = (setter: (v: string) => void) => (v: string) => {
    setter(v);
    if (confirm.data != null || confirm.isPending) {
      confirm.reset();
      setStale(true);
    }
  };

  const simulate = () => {
    const parsed = parseConfirmTradePlanForm({ price, stop, target });
    if (!parsed.success) {
      setErrors(parsed.errors);
      return;
    }
    setErrors({});
    setStale(false);
    confirm.mutate({
      id: plan.id,
      currentStatus: plan.status,
      ...parsed.data,
    });
  };

  const savePlan = () => {
    const parsed = parseConfirmTradePlanForm({ price, stop, target });
    if (!parsed.success) {
      setErrors(parsed.errors);
      return;
    }
    setErrors({});
    save.mutate({ id: plan.id, currentStatus: plan.status, ...parsed.data }, { onSuccess: () => onOpenChange(false) });
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        if (!o) close();
        else onOpenChange(true);
      }}
      title={`确认执行 · ${plan.stock_name ?? plan.ts_code ?? ""}`}
      description={`${plan.direction ?? ""} ${plan.ts_code ?? ""}`}
      footer={<ConfirmExecuteFooter confirming={confirm.isPending} saving={save.isPending} hasResult={result != null} disabled={gate.disabled} title={gate.title} onCancel={cancel} onSimulate={simulate} onSave={savePlan} />}
    >
      <ConfirmExecuteContent
        price={price} stop={stop} target={target} result={result}
        onPriceChange={bindParam(setPrice)} onStopChange={bindParam(setStop)} onTargetChange={bindParam(setTarget)}
      />
      <TradePlanFieldErrors errors={errors} />
    </Dialog>
  );
}
