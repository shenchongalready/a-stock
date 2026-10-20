import { useState } from "react";
import { Dialog } from "@/components/ui/Dialog";
import { Button } from "@/components/ui/Button";
import { Field, Input, Select } from "@/components/ui/Input";
import { useAddCashFlow } from "@/api/hooks/portfolio";
import { ConfirmSubmitButton } from "./ConfirmSubmitButton";

/**
 * FE-F102 ②入金/出金(CashFlowCreate 真形:必填 flow_type/flow_date/amount)。
 * flow_type=中文真值域(入金/出金·镜像存量行与后端口径);金额输入恒正数,
 * 出金提交为负(镜像存量行形:出金 -20000)。
 */
export function CashFlowDialog({ accountId, open, onOpenChange }: { accountId?: string; open: boolean; onOpenChange: (o: boolean) => void }) {
  const add = useAddCashFlow(accountId);
  const [flowType, setFlowType] = useState<"入金" | "出金">("入金");
  const [amount, setAmount] = useState("");
  const [date, setDate] = useState("");
  const [note, setNote] = useState("");
  const valid = amount !== "" && Number(amount) > 0 && date.trim() !== "";

  const submit = () => {
    const v = Number(amount);
    add.mutate(
      {
        flow_type: flowType,
        flow_date: date,
        amount: flowType === "出金" ? -v : v,
        ...(note.trim() ? { note: note.trim() } : {}),
      },
      { onSuccess: () => onOpenChange(false) },
    );
  };

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="记一笔资金流水"
      description="手动记账(银证转入/转出)·非真实转账指令"
      footer={
        <>
          <Button variant="secondary" size="sm" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <ConfirmSubmitButton label="记一笔" pending={add.isPending} disabled={!valid} onConfirm={submit} />
        </>
      }
    >
      <div className="grid grid-cols-2 gap-sp-3">
        <Field label="方向">
          <Select value={flowType} onChange={(e) => setFlowType(e.target.value as "入金" | "出金")} aria-label="流水方向">
            <option value="入金">入金</option>
            <option value="出金">出金</option>
          </Select>
        </Field>
        <Field label="日期(必填)">
          <Input type="date" value={date} onChange={(e) => setDate(e.target.value)} />
        </Field>
        <Field label="金额(正数·出金自动记负)">
          <Input type="number" inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} className="num tabular-nums" />
        </Field>
        <Field label="备注(可空)">
          <Input value={note} onChange={(e) => setNote(e.target.value)} placeholder="如:银证转入" />
        </Field>
      </div>
    </Dialog>
  );
}
