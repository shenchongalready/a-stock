import { Dialog } from "@/components/ui/Dialog";
import { Button } from "@/components/ui/Button";
import { useDeleteAlertRule } from "@/api/hooks/decision";
import type { AlertRule } from "@/api/schemas/decision";
import { AlertRuleFields } from "./AlertRuleFields";
import { useAlertRuleEditor } from "./useAlertRuleEditor";

/** 新建/编辑表单：打开表单是第一步，footer 明示“确认”后才写。 */
export function AlertRuleDialog({ rule, open, onOpenChange }: { rule?: AlertRule; open: boolean; onOpenChange: (open: boolean) => void }) {
  const { editing, pending, form, submit, changeOpen } = useAlertRuleEditor(rule, open, onOpenChange);

  return (
    <Dialog
      open={open}
      onOpenChange={changeOpen}
      title={editing ? `编辑预警 · ${rule?.stock_name ?? rule?.ts_code ?? ""}` : "新建预警规则"}
      description="保存会写入真实预警规则；请核对标的、比较符和阈值后确认。"
      footer={
        <>
          <Button variant="secondary" size="sm" onClick={() => changeOpen(false)}>取消</Button>
          <Button variant="primary" size="sm" disabled={pending} onClick={() => void submit()}>
            {pending ? "提交中…" : editing ? "确认保存" : "确认创建"}
          </Button>
        </>
      }
    >
      <AlertRuleFields form={form} editing={editing} onSubmit={() => void submit()} />
    </Dialog>
  );
}

/** 删除必须独立二次确认，不复用行按钮直接写。 */
export function DeleteAlertRuleDialog({ rule, open, onOpenChange }: { rule?: AlertRule; open: boolean; onOpenChange: (open: boolean) => void }) {
  const remove = useDeleteAlertRule();
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="删除预警规则"
      description={`将删除「${rule?.stock_name ?? rule?.ts_code ?? "该标的"}」的 ${rule?.rule_type ?? "预警"}，删除后不再监控。`}
      footer={
        <>
          <Button variant="secondary" size="sm" onClick={() => onOpenChange(false)}>取消</Button>
          <Button
            variant="primary"
            size="sm"
            disabled={remove.isPending || rule?.id == null}
            onClick={() => rule?.id != null && remove.mutate(rule.id, { onSuccess: () => onOpenChange(false) })}
          >
            {remove.isPending ? "删除中…" : "确认删除"}
          </Button>
        </>
      }
    >
      <p className="rounded-card bg-warn-surface p-sp-3 text-xs text-secondary">这是写操作。请确认该规则确实不再需要。</p>
    </Dialog>
  );
}
