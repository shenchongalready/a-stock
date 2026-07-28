import { useEffect, useRef } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { useForm } from "react-hook-form";
import { useCreateAlertRule, useUpdateAlertRule } from "@/api/hooks/decision";
import { alertRuleCreateSchema, type AlertRule, type AlertRuleCreateInput } from "@/api/schemas/decision";
import { useOwnedAsyncAction } from "@/lib/useOwnedAsyncAction";
import { COMPARATORS, RULE_TYPES, STATUSES } from "./AlertRuleFields";

function defaults(rule?: AlertRule): AlertRuleCreateInput {
  return {
    ts_code: rule?.ts_code ?? "",
    stock_name: rule?.stock_name ?? null,
    rule_type: RULE_TYPES.some(([value]) => value === rule?.rule_type) ? rule?.rule_type as AlertRuleCreateInput["rule_type"] : "PRICE_REACH_BUY",
    comparator: COMPARATORS.some(([value]) => value === rule?.comparator) ? rule?.comparator as AlertRuleCreateInput["comparator"] : "LTE",
    threshold_value: rule?.threshold_value ?? null,
    cooldown_seconds: rule?.cooldown_seconds ?? 3600,
    valid_until: rule?.valid_until ?? null,
    status: STATUSES.includes((rule?.status ?? "") as AlertRuleCreateInput["status"]) ? rule?.status as AlertRuleCreateInput["status"] : "ACTIVE",
  };
}

export function useAlertRuleEditor(rule: AlertRule | undefined, open: boolean, onOpenChange: (open: boolean) => void) {
  const create = useCreateAlertRule();
  const update = useUpdateAlertRule();
  const editing = rule?.id != null;
  const identity = editing ? `edit:${String(rule.id)}` : "create";
  const editor = useRef({ open: false, identity: "closed", generation: 0 });
  if (editor.current.open !== open || (open && editor.current.identity !== identity)) {
    editor.current = { open, identity: open ? identity : "closed", generation: editor.current.generation + 1 };
  }
  const generation = editor.current.generation;
  const action = useOwnedAsyncAction({ scope: identity, generation });
  const form = useForm<AlertRuleCreateInput>({ resolver: zodResolver(alertRuleCreateSchema), defaultValues: defaults(rule) });
  useEffect(() => { if (open) form.reset(defaults(rule)); }, [form, open, rule]);
  const changeOpen = (nextOpen: boolean) => {
    if (editor.current.open !== nextOpen) editor.current = { open: nextOpen, identity: nextOpen ? identity : "closed", generation: editor.current.generation + 1 };
    onOpenChange(nextOpen);
  };
  const submit = form.handleSubmit((values) => {
    const requestGeneration = editor.current.generation;
    void action.run(
      () => editing
        ? update.mutateAsync({ id: rule.id!, patch: { comparator: values.comparator, threshold_value: values.threshold_value, cooldown_seconds: values.cooldown_seconds, valid_until: values.valid_until, status: values.status } })
        : create.mutateAsync(values, `alert-create:${requestGeneration}`),
      { onSuccess: () => changeOpen(false) },
    );
  });
  return { editing, pending: action.pending, form, submit, changeOpen };
}
