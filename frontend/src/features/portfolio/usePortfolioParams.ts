import { useEffect, useRef } from "react";
import { useSearchParams } from "react-router-dom";
import { useInvestmentAccounts } from "@/api/hooks/portfolio";

export type PortfolioMode = "live" | "target";

/** FE-BUG-ACCT:默认账户选择(is_default 优先 → 第一个;空/未载 → undefined)。与 Header 视觉默认同一计算式。 */
export function defaultAccountId(accounts: Array<{ id?: unknown; is_default?: boolean | null }> | undefined): string | undefined {
  const hit = accounts?.find((a) => a.is_default) ?? accounts?.[0];
  return hit?.id != null ? String(hit.id) : undefined;
}

type AccountRow = { id?: unknown; is_default?: boolean | null };

export interface PortfolioAccountResolution {
  accountId?: string;
  urlAccountInvalid: boolean;
  accountReady: boolean;
}

/** 当前用户账户列表是唯一白名单；URL 只在精确命中列表 ID 时可进入账户消费者。 */
export function resolvePortfolioAccount(accounts: AccountRow[], urlAccount: string | null): PortfolioAccountResolution {
  const fallbackId = defaultAccountId(accounts);
  if (urlAccount == null) {
    return { accountId: fallbackId, urlAccountInvalid: false, accountReady: fallbackId != null };
  }
  const valid = accounts.some((account) => account.id != null && String(account.id) === urlAccount);
  return {
    accountId: valid ? urlAccount : fallbackId,
    urlAccountInvalid: !valid,
    accountReady: valid,
  };
}

/**
 * 组合页 URL 即状态(PAGESPEC §4):`?account=<id>&mode=live|target`。账户/模式可分享、可前进后退。
 * FE-BUG-ACCT:URL 无 ?account 时 accountId 与 Header 视觉默认**同源**(旧版仅 Header 组件内算默认,
 * params 仍空 → 子视图 backtest 等裸发漏 account_id 422);账户查询三态供页面在挂载数据消费者前分流。
 */
export function usePortfolioParams({ normalizeInvalidUrl = false }: { normalizeInvalidUrl?: boolean } = {}) {
  const [sp, setSp] = useSearchParams();
  const accounts = useInvestmentAccounts();
  const urlAccount = sp.get("account");
  // 后台刷新期间即使 React Query 留有旧 data，也不能用上一用户/旧属主列表猜账户。
  const accountsReady = accounts.isSuccess && !accounts.isFetching;
  const resolution = accountsReady
    ? resolvePortfolioAccount(accounts.data, urlAccount)
    : { accountId: undefined, urlAccountInvalid: false, accountReady: false };
  const accountId = resolution.accountId;
  const mode: PortfolioMode = sp.get("mode") === "target" ? "target" : "live";
  const searchKey = sp.toString();
  const normalizationRef = useRef<string | null>(null);

  // 只有 PortfolioPage 是归一 owner；Header 内多个只读 hook 实例绝不各自 replace。
  useEffect(() => {
    const canNormalize = normalizeInvalidUrl && accountsReady && resolution.urlAccountInvalid;
    if (!canNormalize) {
      if (!resolution.urlAccountInvalid) normalizationRef.current = null;
      return;
    }
    const next = new URLSearchParams(searchKey);
    if (resolution.accountId) next.set("account", resolution.accountId);
    else next.delete("account");
    const nextKey = next.toString();
    if (nextKey === searchKey) return;
    const operationKey = `${searchKey}=>${nextKey}`;
    if (normalizationRef.current === operationKey) return;
    normalizationRef.current = operationKey;
    setSp(next, { replace: true });
  }, [accountsReady, normalizeInvalidUrl, resolution.accountId, resolution.urlAccountInvalid, searchKey, setSp]);

  const setAccount = (id: string) => {
    const next = new URLSearchParams(sp);
    if (id) next.set("account", id);
    else next.delete("account");
    setSp(next, { replace: true });
  };
  const setMode = (m: PortfolioMode) => {
    const next = new URLSearchParams(sp);
    next.set("mode", m);
    setSp(next, { replace: true });
  };

  const accountsError = accounts.isError;
  const accountsEmpty = accountsReady && accounts.data.length === 0;

  return {
    accountId,
    accountReady: accountsReady && resolution.accountReady,
    accountNormalizing: accountsReady && resolution.urlAccountInvalid,
    mode,
    setAccount,
    setMode,
    accountsPending: accounts.isPending || accounts.isFetching,
    accountsError,
    accountsEmpty,
    refetchAccounts: accounts.refetch,
  };
}
