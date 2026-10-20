import { useState } from "react";
import { AlertTriangle, Plus, Upload } from "lucide-react";
import { cn } from "@/lib/cn";
import { Button } from "@/components/ui/Button";
import { useInvestmentAccounts } from "@/api/hooks/portfolio";
import { usePortfolioParams, type PortfolioMode } from "./usePortfolioParams";
import { Select } from "@/components/ui/Input";
import { CreateAccountDialog } from "./CreateAccountDialog";
import { EmptyState } from "@/components/ui/DataBlock";
import { Card, CardBody } from "@/components/data/Card";

/** 账户切换器(`curAccount`/`accountList`,URL 即状态)。原生 select、无额外依赖。 */
function AccountSwitcher() {
  // FE-BUG-ACCT:视觉默认不再本组件私算——usePortfolioParams 已同源给默认(子视图同一 account_id)。
  const { accountId, accountNormalizing, setAccount } = usePortfolioParams();
  const q = useInvestmentAccounts();
  const accounts = q.isSuccess && !q.isFetching ? q.data : [];
  const current = accountId;
  const [createOpen, setCreateOpen] = useState(false);
  const selectLabel = q.isPending || q.isFetching ? "账户加载中…" : q.isError ? "账户读取失败" : "暂无账户";

  return (
    <div className="flex items-center gap-sp-2">
      <Select
        value={current != null ? String(current) : ""}
        onChange={(e) => setAccount(e.target.value)}
        aria-label="切换账户"
        className="w-auto bg-card py-sp-1"
        disabled={q.isPending || q.isFetching || q.isError || accounts.length === 0 || accountNormalizing}
      >
        {accounts.length === 0 ? <option value="">{selectLabel}</option> : null}
        {accounts.map((a) => (
          <option key={String(a.id)} value={String(a.id)}>
            {a.account_name ?? a.name ?? `账户 ${a.id}`}
            {a.broker_name ?? a.broker ? ` · ${a.broker_name ?? a.broker}` : ""}
          </option>
        ))}
      </Select>
      {/* FE-F102 ①:POST /investment-accounts 已 ready·占位解禁;成功即选中新账户。 */}
      <Button variant="secondary" size="sm" onClick={() => setCreateOpen(true)}>
        <Plus size={14} aria-hidden /> 新建
      </Button>
      <CreateAccountDialog open={createOpen} onOpenChange={setCreateOpen} onCreated={(id) => setAccount(id)} />
    </div>
  );
}

/** 实盘 / 目标模式(`pfModeBtns`)。 */
function ModeToggle() {
  const { mode, setMode } = usePortfolioParams();
  return (
    <div className="flex items-center gap-sp-1 rounded-btn bg-sunken p-sp-1">
      {(["live", "target"] as PortfolioMode[]).map((m) => (
        <button
          key={m}
          type="button"
          onClick={() => setMode(m)}
          className={cn(
            "rounded-btn px-sp-3 py-sp-1 text-xs transition-colors",
            mode === m ? "bg-card font-medium text-primary shadow-sm" : "text-secondary hover:text-primary",
          )}
        >
          {m === "live" ? "实盘" : "目标"}
        </button>
      ))}
    </div>
  );
}

/** 组合页头:账户切换 + 模式 + 模式警示条(实盘=未接券商/补录;目标=仅建议不下单)。 */
export function PortfolioHeader({ onAddTrade }: { onAddTrade: () => void }) {
  const { accountReady, mode } = usePortfolioParams();
  return (
    <div className="flex flex-col gap-sp-3">
      <div className="flex flex-wrap items-center justify-between gap-sp-3">
        <div className="flex items-center gap-sp-3">
          <h1 className="text-lg font-semibold text-primary">组合</h1>
          <AccountSwitcher />
        </div>
        <ModeToggle />
      </div>

      {mode === "target" ? (
        <div className="flex items-center gap-sp-2 rounded-card bg-bull-surface px-sp-3 py-sp-2 text-xs text-secondary">
          <AlertTriangle size={14} className="shrink-0 text-bull-text" aria-hidden />
          <span>
            <strong className="text-primary">目标模式 · 仅建议。</strong>仅提供调仓建议，不执行任何真实下单，也不代表已保存目标组合。
          </span>
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-sp-2 rounded-card bg-sunken px-sp-3 py-sp-2 text-xs text-secondary">
          <span>未接券商 API · 持仓由成交流水汇总。</span>
          <div className="ml-auto flex items-center gap-sp-2">
            <Button variant="secondary" size="sm" disabled title="导入 CSV(占位,待后端导入端点)">
              <Upload size={14} aria-hidden /> 导入 CSV
            </Button>
            <Button variant="primary" size="sm" onClick={onAddTrade} disabled={!accountReady} title={!accountReady ? "请先选择有效账户" : undefined}>
              <Plus size={14} aria-hidden /> 补录成交
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}

/** 真实零账户行动空态:只提供建户入口,不暗示存在默认账户或可补录成交。 */
export function PortfolioAccountEmpty({ onCreate }: { onCreate: () => void }) {
  return (
    <Card>
      <CardBody>
        <EmptyState
          kind="onboarding"
          title="尚未创建投资账户"
          description="先新建账户，再录入成交或查看组合分析。"
          action={(
            <Button variant="primary" size="sm" onClick={onCreate}>
              <Plus size={14} aria-hidden /> 新建账户
            </Button>
          )}
        />
      </CardBody>
    </Card>
  );
}
