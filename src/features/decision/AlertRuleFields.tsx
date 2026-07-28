import type { UseFormReturn } from "react-hook-form";
import { Field, Input, Select } from "@/components/ui/Input";
import type { AlertRuleCreateInput } from "@/api/schemas/decision";
import { ALERT_RULE_STATUS_LABELS, ALERT_RULE_TYPE_LABELS, labelOf } from "@/lib/enumLabels";

export const RULE_TYPES = Object.entries(ALERT_RULE_TYPE_LABELS);
export const COMPARATORS = [["LTE", "≤"], ["GTE", "≥"], ["LT", "<"], ["GT", ">"], ["EQ", "="]] as const;
export const STATUSES = ["ACTIVE", "PAUSED", "TRIGGERED", "EXPIRED"] as const;

export function AlertRuleFields({ form, editing, onSubmit }: { form: UseFormReturn<AlertRuleCreateInput>; editing: boolean; onSubmit: () => void }) {
  return (
    <form className="grid grid-cols-1 gap-sp-3 sm:grid-cols-2" onSubmit={(event) => { event.preventDefault(); onSubmit(); }}>
      <Field label="股票代码" error={form.formState.errors.ts_code?.message}>
        <Input className="num uppercase" disabled={editing} placeholder="600519.SH" {...form.register("ts_code")} />
      </Field>
      <Field label="股票名称(可空)" error={form.formState.errors.stock_name?.message}>
        <Input disabled={editing} {...form.register("stock_name", { setValueAs: (value) => value || null })} />
      </Field>
      <Field label="规则类型" error={form.formState.errors.rule_type?.message}>
        <Select disabled={editing} {...form.register("rule_type")}>
          {RULE_TYPES.map(([value, label]) => <option key={value} value={value} title={value}>{label}</option>)}
        </Select>
      </Field>
      <Field label="比较符" error={form.formState.errors.comparator?.message}>
        <Select {...form.register("comparator")}>
          {COMPARATORS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </Select>
      </Field>
      <Field label="阈值(事件型可空)" error={form.formState.errors.threshold_value?.message}>
        <Input type="number" min={0} step="any" className="num" {...form.register("threshold_value", { setValueAs: (value) => value === "" ? null : Number(value) })} />
      </Field>
      <Field label="冷却秒数" error={form.formState.errors.cooldown_seconds?.message}>
        <Input type="number" min={0} max={86400} className="num" {...form.register("cooldown_seconds", { valueAsNumber: true })} />
      </Field>
      <Field label="有效期(可空)" error={form.formState.errors.valid_until?.message}>
        <Input type="date" {...form.register("valid_until", { setValueAs: (value) => value || null })} />
      </Field>
      <Field label="状态" error={form.formState.errors.status?.message}>
        <Select {...form.register("status")}>{STATUSES.map((status) => <option key={status} value={status} title={status}>{labelOf(ALERT_RULE_STATUS_LABELS, status)}</option>)}</Select>
      </Field>
    </form>
  );
}
