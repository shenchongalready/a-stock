import { useState } from "react";
import { Tabs } from "@/components/ui/Tabs";
import { ErrorState, Skeleton } from "@/components/ui/DataBlock";
import { PortfolioAccountEmpty, PortfolioHeader } from "@/features/portfolio/PortfolioHeader";
import { PortfolioStats } from "@/features/portfolio/PortfolioStats";
import { PortfolioHoldings } from "@/features/portfolio/PortfolioHoldings";
import { PortfolioLedger } from "@/features/portfolio/PortfolioLedger";
import { PortfolioCash } from "@/features/portfolio/PortfolioCash";
import { PortfolioReview } from "@/features/portfolio/PortfolioReview";
import { PortfolioValuation } from "@/features/portfolio/PortfolioValuation";
import { PortfolioBenchmark } from "@/features/portfolio/PortfolioBenchmark";
import { PortfolioBacktest } from "@/features/portfolio/PortfolioBacktest";
import { PortfolioRisk } from "@/features/portfolio/PortfolioRisk";
import { PortfolioAttribution } from "@/features/portfolio/PortfolioAttribution";
import { PortfolioRebalance } from "@/features/portfolio/PortfolioRebalance";
import { TradeModal } from "@/features/portfolio/TradeModal";
import { usePortfolioParams } from "@/features/portfolio/usePortfolioParams";
import { CreateAccountDialog } from "@/features/portfolio/CreateAccountDialog";

/**
 * 组合 `/portfolio`(PAGESPEC §4 `.dc 1055–1460`):账户切换 + 实盘/目标 + stat 条 + pfTabs 10 视图。
 * 批 A:骨架 + 持仓/交易流水/资金流水/交易复盘 + 补录弹窗;批 B:估值/对标/回测/风险/归因/调仓。
 * 动作层:补录成交=手动流水非下单;实盘不下单、目标仅建议。页面只组合 features/portfolio。
 */
export default function PortfolioPage() {
  // 单一 URL 归一 owner；Header 内各 hook 实例只读，不触发重复 replace。
  const { accountId, accountReady, accountNormalizing, mode, setAccount, accountsPending, accountsError, accountsEmpty, refetchAccounts } = usePortfolioParams({ normalizeInvalidUrl: true });
  const [tradeOpen, setTradeOpen] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);

  // FE-BUG-ACCT:账户列表未载完先挡数据区(骨架),防子视图在默认账户可知前裸发漏 account_id 的 422。
  if (accountsPending) {
    return (
      <div className="flex flex-col gap-sp-3">
        <PortfolioHeader onAddTrade={() => setTradeOpen(true)} />
        <div className="flex flex-col gap-sp-2 py-sp-4" role="status" aria-label="加载账户">
          <Skeleton className="h-4 w-1/3" />
          <Skeleton className="h-4 w-full" />
          <Skeleton className="h-4 w-2/3" />
        </div>
      </div>
    );
  }

  if (accountsError) {
    return (
      <div className="flex flex-col gap-sp-3">
        <PortfolioHeader onAddTrade={() => setTradeOpen(true)} />
        <ErrorState message="账户读取失败" onRetry={() => void refetchAccounts()} />
      </div>
    );
  }

  if (accountsEmpty) {
    return (
      <div className="flex flex-col gap-sp-3">
        <PortfolioHeader onAddTrade={() => setTradeOpen(true)} />
        <PortfolioAccountEmpty onCreate={() => setCreateOpen(true)} />
        <CreateAccountDialog open={createOpen} onOpenChange={setCreateOpen} onCreated={setAccount} />
      </div>
    );
  }

  // 失效 URL 已识别但 replace 尚未落地：只显示真实默认账户，不挂载任何 account-scoped 消费者。
  if (accountNormalizing || !accountReady) {
    return (
      <div className="flex flex-col gap-sp-3">
        <PortfolioHeader onAddTrade={() => setTradeOpen(true)} />
        <div className="flex flex-col gap-sp-2 py-sp-4" role="status" aria-label="正在切换账户">
          <Skeleton className="h-4 w-1/3" />
          <Skeleton className="h-4 w-full" />
          <Skeleton className="h-4 w-2/3" />
        </div>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-sp-3">
      <PortfolioHeader onAddTrade={() => setTradeOpen(true)} />
      {mode === "live" ? <PortfolioStats accountId={accountId} /> : null}

      <Tabs
        items={[
          { value: "holdings", label: mode === "target" ? "目标持仓" : "持仓", content: <PortfolioHoldings accountId={accountId} mode={mode} /> },
          { value: "ledger", label: "交易流水", content: <PortfolioLedger accountId={accountId} onAddTrade={() => setTradeOpen(true)} /> },
          { value: "cash", label: "资金流水", content: <PortfolioCash accountId={accountId} /> },
          { value: "review", label: "交易复盘", content: <PortfolioReview accountId={accountId} /> },
          { value: "valuation", label: "组合估值", content: <PortfolioValuation accountId={accountId} /> },
          { value: "bench", label: "对标", content: <PortfolioBenchmark accountId={accountId} /> },
          { value: "backtest", label: "回测", content: <PortfolioBacktest accountId={accountId} /> },
          { value: "risk", label: "风险态势", content: <PortfolioRisk accountId={accountId} /> },
          { value: "attr", label: "归因", content: <PortfolioAttribution accountId={accountId} /> },
          { value: "rebalance", label: "调仓建议", content: <PortfolioRebalance accountId={accountId} /> },
        ]}
      />

      <TradeModal accountId={accountId} open={tradeOpen} onOpenChange={setTradeOpen} />
    </div>
  );
}
