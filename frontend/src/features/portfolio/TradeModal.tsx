import { useState } from "react";
import { Dialog } from "@/components/ui/Dialog";
import { Button } from "@/components/ui/Button";
import { Field, Input, Select } from "@/components/ui/Input";
import { useAddTrade } from "@/api/hooks/portfolio";
import { ConfirmSubmitButton } from "./ConfirmSubmitButton";

/**
 * 补录成交弹窗(PAGESPEC §4 `tradeModal` 1428 · 动作层):**未接券商 API、手动记一笔流水**,非真实下单。
 * 表单(方向/名称/代码/数量/成交价/费税/日期)→ useAddTrade(POST trades)→ invalidate 账户与组合分析面。
 */
export function TradeModal({ accountId, open, onOpenChange }: { accountId?: string; open: boolean; onOpenChange: (o: boolean) => void }) {
  const add = useAddTrade(accountId);
  const [direction, setDirection] = useState("买入");
  const [tsCode, setTsCode] = useState("");
  const [name, setName] = useState("");
  const [qty, setQty] = useState("");
  const [price, setPrice] = useState("");
  const [date, setDate] = useState("");
  const [fee, setFee] = useState("");
  const [tax, setTax] = useState("");

  const optionalAmountValid = (value: string) => value === "" || (Number.isFinite(Number(value)) && Number(value) >= 0);
  const positiveAmountValid = (value: string) => value !== "" && Number.isFinite(Number(value)) && Number(value) > 0;
  const valid = Boolean(tsCode.trim() && positiveAmountValid(qty) && positiveAmountValid(price) && date.trim() && optionalAmountValid(fee) && optionalAmountValid(tax));

  const submit = () => {
    if (!valid) return;
    add.mutate(
      {
        direction,
        ts_code: tsCode.trim(),
        stock_name: name.trim() || undefined,
        quantity: Number(qty),
        price: Number(price),
        trade_date: date,
        ...(fee === "" ? {} : { fee: Number(fee) }),
        ...(tax === "" ? {} : { tax: Number(tax) }),
      },
      { onSuccess: () => onOpenChange(false) },
    );
  };

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="补录成交"
      description="未接券商 API · 手动记一笔流水(非真实下单)"
      footer={
        <>
          <Button variant="secondary" size="sm" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          {/* FE-F102:写动作统一二次确认(账务写口防误触)。 */}
          <ConfirmSubmitButton label="保存流水" pending={add.isPending} pendingLabel="保存中…" disabled={!valid} onConfirm={submit} />
        </>
      }
    >
      <div className="grid grid-cols-2 gap-sp-3">
        <Field label="方向">
          <Select value={direction} onChange={(e) => setDirection(e.target.value)}>
            <option value="买入">买入</option>
            <option value="卖出">卖出</option>
          </Select>
        </Field>
        <Field label="日期">
          <Input type="date" value={date} onChange={(e) => setDate(e.target.value)} />
        </Field>
        <Field label="代码">
          <Input value={tsCode} onChange={(e) => setTsCode(e.target.value)} placeholder="600519.SH" className="num" />
        </Field>
        <Field label="名称">
          <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="贵州茅台" />
        </Field>
        <Field label="数量">
          <Input type="number" min="0" step="any" inputMode="decimal" value={qty} onChange={(e) => setQty(e.target.value)} className="num" />
        </Field>
        <Field label="成交价">
          <Input type="number" min="0" step="any" inputMode="decimal" value={price} onChange={(e) => setPrice(e.target.value)} className="num" />
        </Field>
        <Field label="手续费（可选）">
          <Input type="number" min="0" step="any" inputMode="decimal" value={fee} onChange={(e) => setFee(e.target.value)} className="num" />
        </Field>
        <Field label="税费（可选）">
          <Input type="number" min="0" step="any" inputMode="decimal" value={tax} onChange={(e) => setTax(e.target.value)} className="num" />
        </Field>
      </div>
    </Dialog>
  );
}
