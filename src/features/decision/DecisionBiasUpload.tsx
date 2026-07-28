import { Play, Upload } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Field, Input, Select } from "@/components/ui/Input";

export type BiasAccountOption = { id: string | number; label: string };

/** FE-HANDOFF-055:上传 + 复盘账户写入门，纯展示组件供页面与视觉基线共用。 */
export function DecisionBiasUpload({
  accounts,
  accountId,
  fileName,
  pending = false,
  accountsPending = false,
  accountsError = false,
  accountRequiredError = false,
  fileError,
  pendingMessage,
  onAccountChange,
  onFileChange,
  onSubmit,
}: {
  accounts: BiasAccountOption[];
  accountId: string;
  fileName?: string;
  pending?: boolean;
  accountsPending?: boolean;
  accountsError?: boolean;
  accountRequiredError?: boolean;
  fileError?: string | null;
  pendingMessage?: string | null;
  onAccountChange: (accountId: string) => void;
  onFileChange: (file: File | null) => boolean | void;
  onSubmit: () => void;
}) {
  const accountValid = accountId !== "" && Number.isInteger(Number(accountId)) && Number(accountId) > 0;
  const noAccounts = !accountsPending && !accountsError && accounts.length === 0;
  return (
    <div className="flex flex-col gap-sp-2">
      <div className="grid grid-cols-1 items-end gap-sp-2 md:grid-cols-[minmax(0,1.4fr)_minmax(12rem,1fr)_auto]">
        <Field label="券商流水文件">
          <Input
            type="file"
            accept=".csv,.xlsx,.xls"
            aria-label="券商流水文件"
            disabled={pending}
            onChange={(event) => {
              const nextFile = event.target.files?.[0] ?? null;
              const accepted = onFileChange(nextFile);
              if (nextFile && accepted === false) event.target.value = "";
            }}
          />
        </Field>
        <Field label="保存到复盘账户">
          <Select aria-label="保存到复盘账户" value={accountId} disabled={pending || accountsPending || accountsError || noAccounts} onChange={(event) => onAccountChange(event.target.value)}>
            <option value="">请选择账户</option>
            {accounts.map((account) => <option key={String(account.id)} value={String(account.id)}>{account.label}</option>)}
          </Select>
        </Field>
        <Button variant="primary" size="sm" disabled={pending || !fileName || !accountValid || accountsPending || accountsError} onClick={onSubmit}>
          {pending ? <Upload size={14} aria-hidden /> : <Play size={14} aria-hidden />}
          {pending ? "上传中…" : "上传并保存复盘"}
        </Button>
      </div>
      {fileName ? <p className="text-[11px] text-meta">已选择:{fileName} · 失败后保留文件与账户,可直接修正重试。</p> : null}
      {pendingMessage ? <p role="status" className="text-xs text-info">{pendingMessage}</p> : null}
      {noAccounts ? <p className="text-xs text-warn-text">暂无可用账户，保存复盘前请先到 <a href="/portfolio" className="underline">组合页新建账户</a>。</p> : null}
      {accountsError ? <p className="text-xs text-warn-text">账户读取失败，暂不能保存复盘。</p> : null}
      {accountRequiredError ? <p role="alert" className="text-xs text-warn-text">未保存：请选择当前用户账户后重试；所选文件与账户状态已保留。</p> : null}
      {fileError ? <p role="alert" className="text-xs text-warn-text">{fileError}</p> : null}
    </div>
  );
}
