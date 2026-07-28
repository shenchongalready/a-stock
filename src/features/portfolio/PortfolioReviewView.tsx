import { ApiError } from "@/api/client";
import type { PortfolioReviewPage } from "@/api/schemas/portfolio";
import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { SourceBadge } from "@/components/data/SourceBadge";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { PortfolioReviewCard } from "./PortfolioReviewCard";
import { PortfolioReviewPager } from "./PortfolioReviewPager";

interface Props {
  query: {
    data: PortfolioReviewPage | undefined;
    error: unknown;
    isPending: boolean;
    isError: boolean;
    isFetching?: boolean;
    refetch: () => void;
  };
  pageIndex: number;
  onPrevious: () => void;
  onNext: () => void;
  onFirst: () => void;
}

const actionClass = "rounded-btn border border-line px-sp-3 py-sp-1 text-xs text-secondary transition-colors hover:bg-sunken";

export function PortfolioReviewView({ query, pageIndex, onPrevious, onNext, onFirst }: Props) {
  const invalidCursor = pageIndex > 0 && query.data === undefined && query.error instanceof ApiError && query.error.status === 400;
  const changingPage = pageIndex > 0 && query.data === undefined && query.isPending;
  return (
    <Card>
      <SectionHeader title="交易复盘" meta={<SourceBadge label="复盘" endpoint="/investment-accounts/reviews" />} />
      <CardBody>
        {invalidCursor ? (
          <EmptyState
            kind="action"
            title="复盘读取失败"
            description="分页游标已失效，请回到第一页重新读取。"
            action={<button type="button" className={actionClass} onClick={onFirst}>回到第一页</button>}
          />
        ) : (
          <DataBlock
            query={query}
            isEmpty={(page) => page.items.length === 0}
            empty={<EmptyState title="暂无复盘" description="平仓后沉淀当初理由 vs 实际结果" />}
            errorMessage="复盘读取失败"
          >
            {(page) => <div className="flex flex-col gap-sp-3">
              <div className="grid grid-cols-1 gap-sp-3 lg:grid-cols-2">
                {page.items.map((review, index) => <PortfolioReviewCard key={review.id != null ? String(review.id) : index} review={review} fallbackKey={index} />)}
              </div>
              <PortfolioReviewPager page={page} pageIndex={pageIndex} onPrevious={onPrevious} onNext={onNext} />
            </div>}
          </DataBlock>
        )}
        {changingPage ? (
          <div className="mt-sp-3 flex justify-end border-t border-line pt-sp-3">
            <button type="button" className={actionClass} onClick={onPrevious}>上一页</button>
          </div>
        ) : null}
      </CardBody>
    </Card>
  );
}
