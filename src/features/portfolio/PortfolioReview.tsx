import { useState } from "react";
import { usePortfolioReviews } from "@/api/hooks/portfolio";
import { PortfolioReviewView } from "./PortfolioReviewView";

interface PagingState {
  index: number;
  cursors: Array<string | null>;
}

function AccountReview({ accountId }: { accountId?: string }) {
  const [paging, setPaging] = useState<PagingState>({ index: 0, cursors: [null] });
  const cursor = paging.cursors[paging.index] ?? null;
  const query = usePortfolioReviews(accountId, cursor);
  const nextCursor = query.data?.has_more ? query.data.next_cursor : null;

  const next = () => {
    if (!nextCursor) return;
    setPaging((current) => ({
      index: current.index + 1,
      cursors: [...current.cursors.slice(0, current.index + 1), nextCursor],
    }));
  };

  return <PortfolioReviewView
    query={query}
    pageIndex={paging.index}
    onPrevious={() => setPaging((current) => ({ ...current, index: Math.max(0, current.index - 1) }))}
    onNext={next}
    onFirst={() => setPaging({ index: 0, cursors: [null] })}
  />;
}

/** 账户 key 同步重建分页 owner，旧账户 observer 立即卸载并 Abort。 */
export function PortfolioReview({ accountId }: { accountId?: string }) {
  return <AccountReview key={accountId ?? "no-account"} accountId={accountId} />;
}
