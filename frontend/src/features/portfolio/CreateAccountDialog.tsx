import { useState } from "react";
import { Dialog } from "@/components/ui/Dialog";
import { Button } from "@/components/ui/Button";
import { Field, Input } from "@/components/ui/Input";
import { useCreateAccount } from "@/api/hooks/portfolio";
import { ConfirmSubmitButton } from "./ConfirmSubmitButton";

/**
 * FE-F102 ①新建账户(AccountCreate 真形:必填 account_name;broker_name 缺省后端补「未设置券商」;
 * account_type/currency 用后端默认 SECURITIES/CNY 不做输入)。成功 onCreated(新 id) 交调用方选中。
 */
export function CreateAccountDialog({ open, onOpenChange, onCreated }: { open: boolean; onOpenChange: (o: boolean) => void; onCreated?: (id: string) => void }) {
  const create = useCreateAccount();
  const [name, setName] = useState("");
  const [broker, setBroker] = useState("");
  const [masked, setMasked] = useState("");
  const valid = name.trim().length > 0;

  const submit = () => {
    create.mutate(
      {
        account_name: name.trim(),
        ...(broker.trim() ? { broker_name: broker.trim() } : {}),
        ...(masked.trim() ? { account_no_masked: masked.trim() } : {}),
      },
      {
        // FUNC-005 P2-03:hook 已 parseStrict(id=schema 必填)——onSuccess 即 id 必达;
        // 坏响应走 onError(hook toast「创建结果异常」),弹窗不关、onCreated 不发,不假成功。
        onSuccess: (acct) => {
          onCreated?.(String(acct.id));
          onOpenChange(false);
        },
      },
    );
  };

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="新建账户"
      description="手动记账账户(未接券商 API·流水自行补录)"
      footer={
        <>
          <Button variant="secondary" size="sm" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <ConfirmSubmitButton label="创建账户" pending={create.isPending} disabled={!valid} onConfirm={submit} />
        </>
      }
    >
      <div className="flex flex-col gap-sp-3">
        <Field label="账户名称(必填)">
          <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="如:主账户" />
        </Field>
        <div className="grid grid-cols-2 gap-sp-3">
          <Field label="券商(可空)">
            <Input value={broker} onChange={(e) => setBroker(e.target.value)} placeholder="缺省「未设置券商」" />
          </Field>
          <Field label="账号掩码(可空)">
            <Input value={masked} onChange={(e) => setMasked(e.target.value)} placeholder="如:****1234" />
          </Field>
        </div>
      </div>
    </Dialog>
  );
}
