import { PORTFOLIO_REVIEW_PAGE_SIZE } from "@/api/hooks/portfolio";
import type { PortfolioReviewPage } from "@/api/schemas/portfolio";

interface Props {
  page: PortfolioReviewPage;
  pageIndex: number;
  onPrevious: () => void;
  onNext: () => void;
}

const buttonClass = "rounded-btn border border-line px-sp-3 py-sp-1 text-xs text-secondary transition-colors hover:bg-sunken disabled:cursor-not-allowed disabled:opacity-40";

export function PortfolioReviewPager({ page, pageIndex, onPrevious, onNext }: Props) {
  const first = page.items.length > 0 ? pageIndex * PORTFOLIO_REVIEW_PAGE_SIZE + 1 : 0;
  const last = page.items.length > 0 ? first + page.items.length - 1 : 0;
  const canNext = page.has_more && page.next_cursor !== null;
  return (
    <nav aria-label="复盘分页" className="flex flex-wrap items-center justify-between gap-sp-2 border-t border-line pt-sp-3">
      <span className="text-xs tabular-nums text-meta">{first}–{last} / 共 {page.total} 条 · 第 {pageIndex + 1} 页</span>
      <div className="flex gap-sp-2">
        <button type="button" className={buttonClass} disabled={pageIndex === 0} onClick={onPrevious}>上一页</button>
        <button type="button" className={buttonClass} disabled={!canNext} onClick={onNext}>下一页</button>
      </div>
    </nav>
  );
}
