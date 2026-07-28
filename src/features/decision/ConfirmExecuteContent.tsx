import { AlertTriangle } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Field, Input } from "@/components/ui/Input";
import type { ConfirmSimulateResult } from "@/api/schemas/decision";
import { ConfirmSimulateResultView } from "./ConfirmSimulateResult";

function PriceField({ label, value, onChange }: { label: string; value: string; onChange: (value: string) => void }) {
  return <Field label={label}><Input type="number" inputMode="decimal" value={value} onChange={(event) => onChange(event.target.value)} className="num tabular-nums" /></Field>;
}

interface ConfirmExecuteContentProps {
  price: string;
  stop: string;
  target: string;
  result?: ConfirmSimulateResult;
  onPriceChange: (value: string) => void;
  onStopChange: (value: string) => void;
  onTargetChange: (value: string) => void;
}

export function ConfirmExecuteContent(props: ConfirmExecuteContentProps) {
  return (
    <div className="flex flex-col gap-sp-4">
      <div className="grid grid-cols-3 gap-sp-3">
        <PriceField label="委托价" value={props.price} onChange={props.onPriceChange} />
        <PriceField label="止损" value={props.stop} onChange={props.onStopChange} />
        <PriceField label="目标" value={props.target} onChange={props.onTargetChange} />
      </div>
      {props.result ? <ConfirmSimulateResultView result={props.result} /> : null}
      <div className="flex items-start gap-sp-2 rounded-card bg-bull-surface p-sp-3 text-xs text-secondary">
        <AlertTriangle size={14} className="mt-0.5 shrink-0 text-bull-text" aria-hidden />
        <span><strong className="text-primary">仅模拟,不会真实下单。</strong>确认后写入决策日志,并按 T+N 回填验证执行质量。本终端不接入下单接口、不产生可执行交易。</span>
      </div>
    </div>
  );
}

export function ConfirmExecuteFooter({ confirming, saving, hasResult, disabled, title, onCancel, onSimulate, onSave }: { confirming: boolean; saving: boolean; hasResult: boolean; disabled: boolean; title?: string; onCancel: () => void; onSimulate: () => void; onSave: () => void }) {
  return <>
    <Button variant="secondary" size="sm" onClick={onCancel}>取消</Button>
    <Button variant="secondary" size="sm" disabled={confirming} onClick={onSimulate}>{confirming ? "校验中…" : hasResult ? "重新校验" : "模拟校验"}</Button>
    <Button variant="primary" size="sm" disabled={disabled || saving} title={title} onClick={onSave}>{saving ? "写入中…" : "写入决策日志"}</Button>
  </>;
}
